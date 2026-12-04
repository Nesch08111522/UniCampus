from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from unifood.main import app
from unifood.persistence.database import get_db
from unifood.persistence.models import Base, CampusSite, Establishment, Membership, Tenant
from unifood.processor import authentication_service


@pytest.fixture()
def role_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, sessionmaker]]:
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
    try:
        with TestClient(app) as client:
            yield client, test_session
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _register(client: TestClient, email: str) -> UUID:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "display_name": "Personal de prueba",
            "password": "UnaClaveLarga#2026",
        },
    )
    assert response.status_code == 201
    return UUID(response.json()["id"])


def _add_memberships(
    test_session: sessionmaker, *, user_id: UUID, establishment_count: int
) -> tuple[Membership, ...]:
    tenant_id = uuid4()
    site_id = uuid4()
    memberships: list[Membership] = []
    with test_session() as session:
        session.add(Tenant(id=tenant_id, name="Concesionario de prueba"))
        session.add(CampusSite(id=site_id, code=f"TEST-{tenant_id.hex[:8]}", name="Campus de prueba"))
        for index in range(establishment_count):
            establishment_id = uuid4()
            session.add(
                Establishment(
                    id=establishment_id,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    slug=f"cafeteria-{index}",
                    name=f"Cafetería {index}",
                    is_active=True,
                )
            )
            membership = Membership(
                tenant_id=tenant_id,
                user_id=user_id,
                establishment_id=establishment_id,
                role="cashier",
                is_active=True,
            )
            memberships.append(membership)
            session.add(membership)
        session.commit()
        for membership in memberships:
            session.refresh(membership)
    return tuple(memberships)


def test_login_uses_active_membership_and_authorizes_only_its_dashboard(role_client) -> None:
    client, test_session = role_client
    user_id = _register(client, "cashier@campus.edu")
    _add_memberships(test_session, user_id=user_id, establishment_count=1)

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "cashier@campus.edu", "password": "UnaClaveLarga#2026"},
    )

    assert login.status_code == 200
    user = login.json()["user"]
    assert user["roles"] == ["cashier"]
    assert user["role"] == "cashier"
    assert user["redirect_path"] == "/cashier/dashboard"
    assert client.get("/cashier/dashboard").status_code == 200
    assert client.get("/kitchen/dashboard").status_code == 403


def test_multiple_establishment_memberships_require_server_validated_context(role_client) -> None:
    client, test_session = role_client
    user_id = _register(client, "multi.cashier@campus.edu")
    memberships = _add_memberships(test_session, user_id=user_id, establishment_count=2)

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "multi.cashier@campus.edu", "password": "UnaClaveLarga#2026"},
    )

    assert login.status_code == 200
    assert login.json()["user"]["role"] is None
    assert login.json()["user"]["redirect_path"] == "/context/select"
    context_page = client.get("/context/select")
    assert context_page.status_code == 200
    assert 'href="/catalog"' in context_page.text
    assert client.get("/cashier/dashboard").status_code == 403

    csrf_token = login.json()["csrf_token"]
    selected = client.post(
        "/api/v1/auth/select-context",
        json={"membership_id": str(memberships[1].id)},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert selected.status_code == 200
    assert selected.json()["user"]["role"] == "cashier"
    assert selected.json()["user"]["redirect_path"] == "/cashier/dashboard"
    assert client.get("/cashier/dashboard").status_code == 200


def test_student_cannot_open_platform_dashboard(role_client) -> None:
    client, _ = role_client
    _register(client, "student@campus.edu")
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "student@campus.edu", "password": "UnaClaveLarga#2026"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["redirect_path"] == "/student/dashboard"
    dashboard_page = client.get("/student/dashboard")
    assert dashboard_page.status_code == 200
    assert 'href="/catalog"' in dashboard_page.text
    assert client.get("/platform/dashboard").status_code == 403


def test_student_account_cannot_create_a_session_from_the_employee_portal(role_client) -> None:
    client, _ = role_client
    _register(client, "student.portal@campus.edu")

    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "student.portal@campus.edu",
            "password": "UnaClaveLarga#2026",
            "portal": "staff",
        },
    )

    assert response.status_code == 403
    assert client.cookies.get("unifood_session") is None
    assert client.get("/api/v1/auth/me").status_code == 401


def test_staff_account_cannot_create_a_student_portal_session(role_client) -> None:
    client, test_session = role_client
    user_id = _register(client, "employee.portal@campus.edu")
    _add_memberships(test_session, user_id=user_id, establishment_count=1)

    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "employee.portal@campus.edu",
            "password": "UnaClaveLarga#2026",
            "portal": "student",
            "remember_me": True,
        },
    )

    assert response.status_code == 403
    assert client.cookies.get("unifood_session") is None


def test_employee_portal_does_not_extend_staff_session_even_if_requested(role_client) -> None:
    client, test_session = role_client
    user_id = _register(client, "employee.duration@campus.edu")
    _add_memberships(test_session, user_id=user_id, establishment_count=1)

    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "employee.duration@campus.edu",
            "password": "UnaClaveLarga#2026",
            "portal": "staff",
            "remember_me": True,
        },
    )

    assert response.status_code == 200
    session_cookie = next(
        value.lower()
        for value in response.headers.get_list("set-cookie")
        if value.startswith("unifood_session=")
    )
    max_age = int(session_cookie.split("max-age=", maxsplit=1)[1].split(";", maxsplit=1)[0])
    assert 0 < max_age < 2_592_000


def test_rls_tenant_scope_is_derived_from_active_membership(role_client, monkeypatch) -> None:
    client, test_session = role_client
    user_id = _register(client, "scoped.cashier@campus.edu")
    membership = _add_memberships(test_session, user_id=user_id, establishment_count=1)[0]

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "scoped.cashier@campus.edu", "password": "UnaClaveLarga#2026"},
    )
    assert login.status_code == 200

    contexts: list[dict[str, object]] = []
    monkeypatch.setattr(
        authentication_service,
        "set_rls_context",
        lambda session, **claims: contexts.append(claims),
    )
    identity = client.get("/api/v1/auth/me")

    assert identity.status_code == 200
    assert any(
        context.get("tenant_id") == membership.tenant_id
        and context.get("user_id") == user_id
        for context in contexts
    )
