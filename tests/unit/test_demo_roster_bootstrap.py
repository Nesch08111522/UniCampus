from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role as AccessRole
from unifood.logic_rules.access_rules import permissions_for_role
from unifood.persistence.models import (
    AuditEvent,
    AuthAuditEvent,
    Base,
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    EstablishmentMembership,
    Membership,
    MembershipRole,
    Permission,
    Product,
    ProductCategory,
    RolePermission,
    SaasAdminGrant,
    Tenant,
    User,
)
from unifood.persistence.models import Role as RoleRecord
from unifood.processor.authentication import verify_password
from unifood.processor.demo_roster_bootstrap import (
    DEMO_EMAILS,
    DemoBootstrapConflict,
    DemoBootstrapSafetyError,
    REQUIRED_ALEMBIC_REVISION,
    provision_demo_roster,
)


@pytest.fixture()
def bootstrap_session() -> Iterator[Session]:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)

    role_rows: dict[AccessRole, RoleRecord] = {}
    permission_rows: dict[str, Permission] = {}
    for role in AccessRole:
        role_row = RoleRecord(
            id=uuid4(),
            code=role.value,
            name=role.value,
            scope="system" if role is AccessRole.SAAS_ADMIN else "tenant",
        )
        role_rows[role] = role_row
        session.add(role_row)
        for code in permissions_for_role(role):
            permission_rows.setdefault(code, Permission(id=uuid4(), code=code, description="test"))
    session.flush()
    session.add_all(permission_rows.values())
    session.flush()
    for role, role_row in role_rows.items():
        for code in permissions_for_role(role):
            session.add(RolePermission(role_id=role_row.id, permission_id=permission_rows[code].id))
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _provision(session: Session, **overrides):
    args = {
        "database_name": "uniFoodBD",
        "confirmed_target": "uniFoodBD",
        "has_bypassrls": True,
        "now": datetime(2026, 12, 4, 2, 16, tzinfo=UTC),
    }
    args.update(overrides)
    return provision_demo_roster(session, **args)


def test_demo_bootstrap_requires_latest_pickup_credential_revision() -> None:
    assert REQUIRED_ALEMBIC_REVISION == "0013_pickup_credential_lifecycle"


def test_demo_bootstrap_allows_phase12_revision_without_dropping_0013() -> None:
    from unifood.processor import demo_roster_bootstrap

    supported = getattr(
        demo_roster_bootstrap,
        "SUPPORTED_ALEMBIC_REVISIONS",
        frozenset({REQUIRED_ALEMBIC_REVISION}),
    )
    assert supported == frozenset(
        {"0013_pickup_credential_lifecycle", "0014_phase12_reporting"}
    )


def test_provisions_exact_demo_roster_with_scoped_roles_and_password_hashes(
    bootstrap_session: Session,
) -> None:
    result = _provision(bootstrap_session)

    assert set(result.credentials) == set(DEMO_EMAILS.values())
    assert len(set(result.credentials.values())) == 6
    assert all(len(password) >= 32 for password in result.credentials.values())

    users = {user.email: user for user in bootstrap_session.scalars(select(User)).all()}
    assert set(users) == set(DEMO_EMAILS.values())
    assert set(users) == {
        "demo.estudiante@unifood.com",
        "demo.caja@unifood.com",
        "demo.cocina@unifood.com",
        "demo.entrega@unifood.com",
        "demo.negocio@unifood.com",
        "demo.saas@unifood.com",
    }
    assert users["demo.estudiante@unifood.com"].display_name == "Estudiante Demo"
    assert users["demo.caja@unifood.com"].display_name == "Operador de Caja Demo"
    assert users["demo.cocina@unifood.com"].display_name == "Operador de Cocina Demo"
    assert users["demo.entrega@unifood.com"].display_name == "Personal de Entrega Demo"
    assert users["demo.negocio@unifood.com"].display_name == "Administrador de Negocio Demo"
    assert users["demo.saas@unifood.com"].display_name == "Administrador de Plataforma Demo"
    for email, password in result.credentials.items():
        assert verify_password(password, users[email].password_hash)
        assert password != users[email].password_hash
        assert users[email].is_active is True
    assert users[DEMO_EMAILS["saas_admin"]].is_saas_admin is False

    tenant = bootstrap_session.get(Tenant, result.tenant_id)
    campus = bootstrap_session.get(CampusSite, result.campus_id)
    establishment = bootstrap_session.get(Establishment, result.establishment_id)
    assert tenant is not None and tenant.name == "VITUTE"
    assert campus is not None and campus.code == "UTP-TRUJILLO"
    assert campus.name == "Universidad Tecnológica del Perú – Sede Trujillo"
    assert establishment is not None and establishment.tenant_id == tenant.id
    assert establishment.site_id == campus.id
    assert establishment.slug == "cafeteria-universidad-trujillo"
    assert establishment.name == "Cafetería VITUTE"
    assert "TRUX-CAF-VITUTE" in (establishment.description or "")

    assigned = bootstrap_session.execute(
        select(User.email, RoleRecord.code, Membership.tenant_id, Membership.establishment_id)
        .join(Membership, Membership.user_id == User.id)
        .join(MembershipRole, MembershipRole.membership_id == Membership.id)
        .join(RoleRecord, RoleRecord.id == MembershipRole.role_id)
    ).all()
    assignments = {
        email: (role, tenant_id, establishment_id)
        for email, role, tenant_id, establishment_id in assigned
    }
    assert DEMO_EMAILS["student"] not in assignments
    for key, expected_role in (
        ("cashier", "cashier"),
        ("kitchen", "kitchen"),
        ("delivery", "delivery"),
    ):
        assert assignments[DEMO_EMAILS[key]] == (expected_role, tenant.id, establishment.id)
    assert assignments[DEMO_EMAILS["tenant_admin"]] == ("tenant_admin", tenant.id, None)
    assert bootstrap_session.scalar(select(func.count()).select_from(EstablishmentMembership)) == 3

    grant = bootstrap_session.get(SaasAdminGrant, users[DEMO_EMAILS["saas_admin"]].id)
    assert grant is not None and grant.revoked_at is None
    assert grant.granted_by_user_id is None
    assert "DEMO" in grant.reason
    saas_permissions = set(
        bootstrap_session.scalars(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(RoleRecord, RoleRecord.id == RolePermission.role_id)
            .where(RoleRecord.code == "saas_admin")
        ).all()
    )
    assert saas_permissions == {
        "tenants:manage",
        "campuses:manage",
        "support:manage",
        "metrics:read",
    }

    category = bootstrap_session.scalar(select(ProductCategory))
    product = bootstrap_session.scalar(select(Product))
    batch = bootstrap_session.scalar(select(Batch))
    inventory = bootstrap_session.scalar(select(BatchProduct))
    assert category is not None and category.name == "DEMO Categoría de prueba"
    assert (
        product is not None
        and product.price_cents == 1000
        and product.category_id == category.id
    )
    assert product.name == "DEMO Producto de prueba"
    assert batch is not None and batch.name == "DEMO Tanda de prueba 7 días"
    assert inventory is not None and inventory.available_quantity == 30
    assert batch.max_orders == 30
    assert inventory.batch_id == batch.id and inventory.product_id == product.id

    assert bootstrap_session.scalar(select(func.count()).select_from(AuditEvent)) >= 1
    bootstrap_audit = bootstrap_session.scalar(
        select(AuditEvent).where(AuditEvent.action == "demo.bootstrap.completed")
    )
    assert bootstrap_audit is not None
    assert bootstrap_audit.details["tenant_code"] == "TENANT-UTP-TRUJILLO"
    assert bootstrap_audit.details["establishment_code"] == "TRUX-CAF-VITUTE"
    auth_audit = bootstrap_session.scalars(select(AuthAuditEvent)).all()
    assert any(
        event.action == "authorization.saas_admin.demo_grant_created" for event in auth_audit
    )
    serialized_audit = repr([event.details for event in auth_audit])
    assert all(password not in serialized_audit for password in result.credentials.values())


def test_refuses_wrong_database_before_any_write(bootstrap_session: Session) -> None:
    with pytest.raises(DemoBootstrapSafetyError):
        _provision(bootstrap_session, database_name="unifood", confirmed_target="uniFoodBD")

    assert bootstrap_session.scalar(select(func.count()).select_from(User)) == 0
    assert bootstrap_session.scalar(select(func.count()).select_from(Tenant)) == 0


def test_refuses_without_bypassrls_before_any_write(bootstrap_session: Session) -> None:
    with pytest.raises(DemoBootstrapSafetyError):
        _provision(bootstrap_session, has_bypassrls=False)

    assert bootstrap_session.scalar(select(func.count()).select_from(User)) == 0
    assert bootstrap_session.scalar(select(func.count()).select_from(CampusSite)) == 0


def test_refuses_if_reserved_demo_email_exists_without_partial_bootstrap(
    bootstrap_session: Session,
) -> None:
    bootstrap_session.add(
        User(
            id=uuid4(),
            email=DEMO_EMAILS["student"],
            display_name="Existing unrelated row",
            password_hash="not-a-real-password-hash",
            is_active=True,
            is_saas_admin=False,
        )
    )
    bootstrap_session.commit()

    with pytest.raises(DemoBootstrapConflict):
        _provision(bootstrap_session)

    assert bootstrap_session.scalar(select(func.count()).select_from(Tenant)) == 0
    assert bootstrap_session.scalar(select(func.count()).select_from(CampusSite)) == 0
    assert bootstrap_session.scalar(select(func.count()).select_from(User)) == 1
