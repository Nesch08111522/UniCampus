from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from unifood.persistence.models import (
    BatchProduct,
    EstablishmentMembership,
    Membership,
    MembershipRole,
    SaasAdminGrant,
    Tenant,
    User,
)
from unifood.processor.authentication_service import login
from unifood.processor.demo_roster_bootstrap import (
    DEMO_EMAILS,
    SUPPORTED_ALEMBIC_REVISIONS,
    DemoBootstrapSafetyError,
    provision_demo_roster,
)


@pytest.fixture()
def isolated_postgres_bootstrap_session() -> Iterator[tuple[Session, Connection, bool]]:
    database_url = os.environ.get("UNIFOOD_TEST_ADMIN_DATABASE_URL")
    if not database_url:
        pytest.skip("Requiere el runner PostgreSQL aislado de docker-compose.test.yml")

    engine = create_engine(database_url, hide_parameters=True)
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        database_name = connection.execute(text("SELECT current_database()")).scalar_one()
        if database_name.casefold() == "unifoodbd":
            pytest.fail("Protección: el test PostgreSQL jamás puede escribir en uniFoodBD")
        has_bypassrls = connection.execute(
            text(
                "SELECT rolsuper OR rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).scalar_one()
        yield session, connection, bool(has_bypassrls)
    finally:
        session.close()
        if outer_transaction.is_active:
            outer_transaction.rollback()
        connection.close()
        engine.dispose()


@pytest.fixture()
def isolated_postgres_runtime_session() -> Iterator[tuple[Session, Connection]]:
    database_url = os.environ.get("UNIFOOD_TEST_RUNTIME_DATABASE_URL")
    if not database_url:
        pytest.skip("Requiere el runner PostgreSQL aislado de docker-compose.test.yml")

    engine = create_engine(database_url, hide_parameters=True)
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        database_name = connection.execute(text("SELECT current_database()")).scalar_one()
        if database_name.casefold() == "unifoodbd":
            pytest.fail("Protección: el test PostgreSQL jamás puede escribir en uniFoodBD")
        yield session, connection
    finally:
        session.close()
        if outer_transaction.is_active:
            outer_transaction.rollback()
        connection.close()
        engine.dispose()


def test_runtime_role_cannot_spoof_bootstrap_privilege(
    isolated_postgres_runtime_session: tuple[Session, Connection],
) -> None:
    session, connection = isolated_postgres_runtime_session
    database_name = connection.execute(text("SELECT current_database()")).scalar_one()
    with pytest.raises(DemoBootstrapSafetyError, match="privileg"):
        provision_demo_roster(
            session,
            database_name=database_name,
            confirmed_target=database_name,
            has_bypassrls=True,
            now=datetime(2026, 12, 4, 2, 16, tzinfo=UTC),
        )


def test_bootstrap_works_against_isolated_postgres_clone_and_rolls_back(
    isolated_postgres_bootstrap_session: tuple[Session, Connection, bool],
) -> None:
    session, connection, has_bypassrls = isolated_postgres_bootstrap_session
    database_name = connection.execute(text("SELECT current_database()")).scalar_one()
    revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    if revision not in SUPPORTED_ALEMBIC_REVISIONS:
        pytest.skip("Bootstrap DEMO requiere una revisión admitida; validar en clon aislado 0014")
    result = provision_demo_roster(
        session,
        database_name=database_name,
        confirmed_target=database_name,
        has_bypassrls=has_bypassrls,
        now=datetime(2026, 12, 4, 2, 16, tzinfo=UTC),
    )

    assert set(result.credentials) == set(DEMO_EMAILS.values())
    expected_profiles = {
        "student": ("student", "/student/dashboard", "orders:create"),
        "cashier": ("cashier", "/cashier/dashboard", "payments:confirm"),
        "kitchen": ("kitchen", "/kitchen/dashboard", "orders:advance_preparation"),
        "delivery": ("delivery", "/delivery/dashboard", "pickup:validate"),
        "tenant_admin": ("tenant_admin", "/business/dashboard", "staff:manage"),
        "saas_admin": ("saas_admin", "/platform/dashboard", "campuses:manage"),
    }
    for profile, email in DEMO_EMAILS.items():
        principal, _, _ = login(session, email=email, password=result.credentials[email])
        expected_role, expected_path, permission = expected_profiles[profile]
        assert principal.role == expected_role
        assert principal.redirect_path == expected_path
        assert principal.has_permission(permission)

    assert session.scalar(select(func.count()).select_from(User)) == 6
    assert session.scalar(select(func.count()).select_from(Tenant)) == 1
    assert session.scalar(select(func.count()).select_from(Membership)) == 4
    assert session.scalar(select(func.count()).select_from(MembershipRole)) == 4
    assert session.scalar(select(func.count()).select_from(EstablishmentMembership)) == 3
    assert session.scalar(select(func.count()).select_from(SaasAdminGrant)) == 1
    assert session.scalar(select(func.count()).select_from(BatchProduct)) == 1
    assert session.execute(text("SELECT count(*) FROM orders")).scalar_one() == 0
    assert session.execute(text("SELECT count(*) FROM payment_attempts")).scalar_one() == 0


def test_bootstrap_rejects_unsupported_postgres_revision(
    isolated_postgres_bootstrap_session: tuple[Session, Connection, bool],
) -> None:
    session, connection, has_bypassrls = isolated_postgres_bootstrap_session
    revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    if revision in SUPPORTED_ALEMBIC_REVISIONS:
        pytest.skip("La protección de revisión se verifica en el clon con migraciones posteriores")
    database_name = connection.execute(text("SELECT current_database()")).scalar_one()
    with pytest.raises(DemoBootstrapSafetyError, match="revisión Alembic"):
        provision_demo_roster(
            session, database_name=database_name, confirmed_target=database_name,
            has_bypassrls=has_bypassrls, now=datetime(2026, 12, 4, 2, 16, tzinfo=UTC),
        )
