from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from unifood.main import app
from unifood.persistence.database import get_db
from unifood.persistence.models import (
    Base,
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    Product,
    Tenant,
)
from unifood.processor import authentication_service


@pytest.fixture()
def order_client(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, str, str, str, str, str, sessionmaker]]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_db():
        with test_session() as session:
            yield session

    monkeypatch.setattr(authentication_service, "set_rls_context", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override_get_db

    tenant_id = uuid4()
    site_id = uuid4()
    establishment_id = uuid4()
    batch_id = uuid4()
    product_a_id = uuid4()
    product_b_id = uuid4()
    now = datetime.now(UTC)
    with test_session() as session:
        session.add(Tenant(id=tenant_id, name="Concesionario de prueba"))
        session.add(CampusSite(id=site_id, code=f"TEST-{site_id.hex[:8]}", name="Campus de prueba"))
        session.add(
            Establishment(
                id=establishment_id,
                tenant_id=tenant_id,
                site_id=site_id,
                slug="cafeteria-prueba",
                name="Cafetería de prueba",
                is_active=True,
            )
        )
        session.add(
            Batch(
                id=batch_id,
                tenant_id=tenant_id,
                establishment_id=establishment_id,
                name="Tanda de prueba",
                starts_at=now - timedelta(minutes=1),
                ends_at=now + timedelta(hours=1),
                is_active=True,
            )
        )
        session.add_all(
            [
                Product(
                    id=product_a_id,
                    tenant_id=tenant_id,
                    establishment_id=establishment_id,
                    name="Producto de prueba A",
                    description="",
                    price_cents=1250,
                    is_active=True,
                ),
                Product(
                    id=product_b_id,
                    tenant_id=tenant_id,
                    establishment_id=establishment_id,
                    name="Producto de prueba B",
                    description="",
                    price_cents=2000,
                    is_active=True,
                ),
                BatchProduct(
                    tenant_id=tenant_id,
                    batch_id=batch_id,
                    product_id=product_a_id,
                    available_quantity=10,
                ),
                BatchProduct(
                    tenant_id=tenant_id,
                    batch_id=batch_id,
                    product_id=product_b_id,
                    available_quantity=10,
                ),
            ]
        )
        session.commit()

    try:
        with TestClient(app) as client:
            registration = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "order.customer@campus.edu",
                    "display_name": "Estudiante de pedidos",
                    "password": "UnaClaveLarga#2026",
                },
            )
            assert registration.status_code == 201
            login = client.post(
                "/api/v1/auth/login",
                json={
                    "email": "order.customer@campus.edu",
                    "password": "UnaClaveLarga#2026",
                },
            )
            assert login.status_code == 200
            client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
            yield (
                client,
                str(establishment_id),
                str(batch_id),
                str(product_a_id),
                str(product_b_id),
                registration.json()["id"],
                test_session,
            )
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
