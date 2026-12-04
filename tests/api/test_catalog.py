from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from unifood.controller.catalog import get_db
from unifood.main import app
from unifood.persistence.models import (
    Base,
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    Product,
    Tenant,
)


@pytest.fixture()
def catalog_client():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    with TestSession.begin() as db:
        tenant_a = Tenant(name="Concesionario Norte")
        tenant_b = Tenant(name="Concesionario Sur")
        site = CampusSite(code="TRU", name="Trujillo")
        db.add_all([tenant_a, tenant_b, site])
        db.flush()
        establishment_a = Establishment(
            tenant_id=tenant_a.id, site_id=site.id, slug="cafeteria-a", name="Cafetería A"
        )
        establishment_b = Establishment(
            tenant_id=tenant_b.id, site_id=site.id, slug="cafeteria-b", name="Cafetería B"
        )
        db.add_all([establishment_a, establishment_b])
        db.flush()
        product_a = Product(
            tenant_id=tenant_a.id,
            establishment_id=establishment_a.id,
            name="Menú criollo",
            description="Plato del día",
            price_cents=1250,
        )
        product_b = Product(
            tenant_id=tenant_b.id,
            establishment_id=establishment_b.id,
            name="Menú ajeno",
            description="No debe aparecer en otro local",
            price_cents=1400,
        )
        db.add_all([product_a, product_b])
        db.flush()
        now = datetime.now(UTC)
        batch_a = Batch(
            tenant_id=tenant_a.id,
            establishment_id=establishment_a.id,
            name="Almuerzo",
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(hours=1),
        )
        batch_b = Batch(
            tenant_id=tenant_b.id,
            establishment_id=establishment_b.id,
            name="Tanda ajena",
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(hours=1),
        )
        db.add_all([batch_a, batch_b])
        db.flush()
        db.add_all(
            [
                BatchProduct(
                    tenant_id=tenant_a.id,
                    batch_id=batch_a.id,
                    product_id=product_a.id,
                    available_quantity=6,
                ),
                BatchProduct(
                    tenant_id=tenant_b.id,
                    batch_id=batch_b.id,
                    product_id=product_b.id,
                    available_quantity=9,
                ),
            ]
        )
        db.flush()
        establishment_id = str(establishment_a.id)
        inactive_establishment_id = str(establishment_b.id)
        establishment_b.is_active = False

    def override_get_db():
        with TestSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, establishment_id, inactive_establishment_id, TestSession
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_menu_returns_active_product_price_and_public_availability(catalog_client) -> None:
    client, establishment_id, _, _ = catalog_client

    response = client.get(f"/api/v1/catalog/establishments/{establishment_id}/menu")

    assert response.status_code == 200
    payload = response.json()
    assert payload["establishment"]["name"] == "Cafetería A"
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["name"] == "Menú criollo"
    assert item["description"] == "Plato del día"
    assert item["price_cents"] == 1250
    assert item["batch_name"] == "Almuerzo"
    assert item["available_quantity"] == 6
    assert set(item) == {
        "product_id", "name", "description", "price_cents", "category_id",
        "category_name", "photo_url", "batch_id", "batch_name", "starts_at",
        "ends_at", "available_quantity"
    }


def test_inactive_establishment_menu_is_not_public(catalog_client) -> None:
    client, _, inactive_establishment_id, _ = catalog_client

    response = client.get(f"/api/v1/catalog/establishments/{inactive_establishment_id}/menu")

    assert response.status_code == 404


def test_menu_hides_future_batches_and_keeps_sold_out_items_visible(catalog_client) -> None:
    from uuid import UUID

    from sqlalchemy import select

    client, establishment_id, _, test_session = catalog_client
    now = datetime.now(UTC)
    with test_session.begin() as db:
        establishment = db.scalar(
            select(Establishment).where(Establishment.id == UUID(establishment_id))
        )
        assert establishment is not None
        current_batch = db.scalar(
            select(Batch).where(
                Batch.establishment_id == establishment.id,
                Batch.is_active.is_(True),
                Batch.starts_at <= now,
                Batch.ends_at > now,
            )
        )
        assert current_batch is not None

        depleted_product = Product(
            tenant_id=establishment.tenant_id,
            establishment_id=establishment.id,
            name="Producto agotado",
            description="Sin unidades",
            price_cents=900,
        )
        future_product = Product(
            tenant_id=establishment.tenant_id,
            establishment_id=establishment.id,
            name="Producto de tanda futura",
            description="Aún no disponible",
            price_cents=1100,
        )
        future_batch = Batch(
            tenant_id=establishment.tenant_id,
            establishment_id=establishment.id,
            name="Tanda futura",
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
            is_active=True,
        )
        db.add_all([depleted_product, future_product, future_batch])
        db.flush()
        db.add_all(
            [
                BatchProduct(
                    tenant_id=establishment.tenant_id,
                    batch_id=current_batch.id,
                    product_id=depleted_product.id,
                    available_quantity=0,
                ),
                BatchProduct(
                    tenant_id=establishment.tenant_id,
                    batch_id=future_batch.id,
                    product_id=future_product.id,
                    available_quantity=4,
                ),
            ]
        )

    response = client.get(f"/api/v1/catalog/establishments/{establishment_id}/menu")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["name"] for item in items] == ["Menú criollo", "Producto agotado"]
    assert items[1]["available_quantity"] == 0
