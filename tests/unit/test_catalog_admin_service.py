from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from unifood.persistence.models import (
    Base,
    CampusSite,
    Establishment,
    Membership,
    Product,
    ProductCategory,
    SessionRecord,
    Tenant,
    User,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.catalog_admin import (
    AdminNotFound,
    deactivate_product,
    list_products,
    save_category,
    save_product,
)


@pytest.fixture()
def business_context():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    tenant_a, tenant_b = uuid4(), uuid4()
    campus_id = uuid4()
    establishment_a, establishment_a_sibling, establishment_b = uuid4(), uuid4(), uuid4()
    user_id, membership_id = uuid4(), uuid4()
    session_id = uuid4()
    with Session(engine, expire_on_commit=False) as db, db.begin():
        db.add_all(
            [
                Tenant(id=tenant_a, name="Concesionario A", status="active"),
                Tenant(id=tenant_b, name="Concesionario B", status="active"),
                CampusSite(id=campus_id, code="campus-compartido", name="Campus Compartido", is_active=True),
                User(id=user_id, email="admin-a@example.test", password_hash="not-used", display_name="Admin A", is_active=True, is_saas_admin=False),
            ]
        )
        db.flush()
        db.add_all(
            [
                Establishment(id=establishment_a, tenant_id=tenant_a, site_id=campus_id, slug="cafeteria-a", name="Cafetería A", is_active=True),
                Establishment(id=establishment_a_sibling, tenant_id=tenant_a, site_id=campus_id, slug="cafeteria-a-dos", name="Cafetería A dos", is_active=True),
                Establishment(id=establishment_b, tenant_id=tenant_b, site_id=campus_id, slug="cafeteria-b", name="Cafetería B", is_active=True),
                Membership(id=membership_id, tenant_id=tenant_a, user_id=user_id, establishment_id=None, role="tenant_admin", is_active=True),
            ]
        )
        db.flush()
        user = db.get(User, user_id)
        membership = db.get(Membership, membership_id)
    principal = AuthenticatedPrincipal(
        user=user,
        session=SessionRecord(
            id=session_id,
            user_id=user_id,
            active_membership_id=membership_id,
            active_establishment_id=None,
            token_hash="token-hash",
            csrf_token_hash="csrf-hash",
            expires_at=datetime.now(UTC),
        ),
        memberships=(membership,),
        membership_roles={membership_id: frozenset({"tenant_admin"})},
        permissions_by_membership={membership_id: frozenset({"catalog:manage", "establishments:manage", "batches:manage", "staff:manage", "tenant:read"})},
        establishments_by_membership={membership_id: ()},
    )
    yield engine, principal, establishment_a, establishment_a_sibling, establishment_b
    engine.dispose()


def test_product_create_update_and_logical_deactivation_are_audited(business_context) -> None:
    engine, principal, establishment_id, _, _ = business_context
    with Session(engine) as db:
        category = save_category(db, principal, establishment_id, {"name": "Desayunos"})
        product = save_product(
            db,
            principal,
            establishment_id,
            {"name": "Avena", "description": "Avena y fruta", "price_cents": 850, "category_id": UUID(category["id"]), "photo_url": "https://images.example.test/avena.webp", "is_available": True},
        )
        updated = save_product(
            db,
            principal,
            establishment_id,
            {"price_cents": 950},
            UUID(product["id"]),
        )
        assert updated["price_cents"] == 950
        disabled = deactivate_product(db, principal, establishment_id, UUID(product["id"]))
        assert disabled["is_active"] is False
        assert len(list_products(db, principal, establishment_id)) == 1
        persisted = db.scalar(select(Product).where(Product.id == UUID(product["id"])))
        assert persisted is not None
        assert persisted.price_cents == 950
        assert persisted.is_active is False


def test_product_patch_can_clear_optional_category_and_photo(business_context) -> None:
    engine, principal, establishment_id, _, _ = business_context
    with Session(engine) as db:
        category = save_category(db, principal, establishment_id, {"name": "Bebidas"})
        product = save_product(
            db,
            principal,
            establishment_id,
            {
                "name": "Agua",
                "price_cents": 200,
                "category_id": UUID(category["id"]),
                "photo_url": "https://images.example.test/agua.webp",
            },
        )

        updated = save_product(
            db,
            principal,
            establishment_id,
            {"category_id": None, "photo_url": None},
            UUID(product["id"]),
        )

        assert updated["category_id"] is None
        assert updated["photo_url"] is None


def test_shared_campus_does_not_allow_tenant_admin_to_read_other_tenant_products(business_context) -> None:
    engine, principal, _, _, foreign_establishment_id = business_context
    with Session(engine) as db:
        with pytest.raises(AdminNotFound):
            list_products(db, principal, foreign_establishment_id)
        assert db.scalar(select(Product.id)) is None


def test_sibling_establishment_in_same_tenant_has_independent_categories(business_context) -> None:
    engine, principal, establishment_id, sibling_id, _ = business_context
    with Session(engine) as db:
        save_category(db, principal, establishment_id, {"name": "Almuerzos"})
        sibling = save_category(db, principal, sibling_id, {"name": "Bebidas"})
        assert sibling["name"] == "Bebidas"
        categories = db.scalars(select(ProductCategory).where(ProductCategory.establishment_id == sibling_id)).all()
        assert [category.name for category in categories] == ["Bebidas"]
