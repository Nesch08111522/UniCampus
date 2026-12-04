from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from unifood.main import app
from unifood.persistence.database import get_db
from unifood.persistence.models import AuthAuditEvent, Base, SessionRecord, User
from unifood.processor import authentication_service


@pytest.fixture()
def auth_security_client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_db():
        with test_session() as db:
            yield db

    monkeypatch.setattr(authentication_service, "set_rls_context", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            client._auth_test_session_factory = test_session
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def register_and_login(client: TestClient) -> dict[str, str]:
    credentials = {
        "email": "seguridad@campus.edu",
        "display_name": "Cuenta Segura",
        "password": "ClaveCorrecta#2026",
    }
    response = client.post("/api/v1/auth/register", json=credentials)
    assert response.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": credentials["email"], "password": credentials["password"]},
    )
    assert login.status_code == 200
    return {"email": credentials["email"], "password": credentials["password"], **login.json()}


def test_invalid_password_uses_the_same_public_error_as_unknown_email(auth_security_client) -> None:
    client = auth_security_client
    register_and_login(client)
    wrong_password = client.post(
        "/api/v1/auth/login",
        json={"email": "seguridad@campus.edu", "password": "Incorrecta#2026"},
    )
    unknown_email = client.post(
        "/api/v1/auth/login",
        json={"email": "nadie@campus.edu", "password": "Incorrecta#2026"},
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json()["detail"] == unknown_email.json()["detail"]


def test_disabled_account_cannot_create_a_session(auth_security_client) -> None:
    client = auth_security_client
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "desactivada@campus.edu",
            "display_name": "Cuenta Desactivada",
            "password": "ClaveCorrecta#2026",
        },
    )
    factory = client._auth_test_session_factory
    with factory() as db:
        user = db.scalar(select(User).where(User.email == "desactivada@campus.edu"))
        assert user is not None
        user.is_active = False
        db.commit()

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "desactivada@campus.edu", "password": "ClaveCorrecta#2026"},
    )
    assert response.status_code == 401
    assert client.cookies.get("unifood_session") is None


def test_expired_session_is_rejected(auth_security_client) -> None:
    client = auth_security_client
    register_and_login(client)
    factory = client._auth_test_session_factory
    with factory() as db:
        record = db.scalar(select(SessionRecord))
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()

    assert client.get("/api/v1/auth/me").status_code == 401


def test_private_identity_route_rejects_anonymous_access(auth_security_client) -> None:
    identity = auth_security_client.get("/api/v1/auth/me")
    order = auth_security_client.get("/api/v1/orders/00000000-0000-0000-0000-000000000001")
    assert identity.status_code == 401
    assert order.status_code == 401


def test_repeated_failed_logins_are_throttled(auth_security_client) -> None:
    client = auth_security_client
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "ataque@campus.edu", "password": "Incorrecta#2026"},
        )
        assert response.status_code == 401
    limited = client.post(
        "/api/v1/auth/login",
        json={"email": "ataque@campus.edu", "password": "Incorrecta#2026"},
    )
    assert limited.status_code == 429
    assert limited.json()["detail"] == "Demasiados intentos. Espera antes de volver a intentarlo."


def test_student_remember_me_persists_cookie_and_server_session_for_30_days(auth_security_client) -> None:
    client = auth_security_client
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "recordarme@campus.edu",
            "display_name": "Estudiante PWA",
            "password": "ClaveCorrecta#2026",
        },
    )
    assert registration.status_code == 201

    login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "recordarme@campus.edu",
            "password": "ClaveCorrecta#2026",
            "portal": "student",
            "remember_me": True,
        },
    )

    assert login.status_code == 200
    session_cookie = next(
        value.lower()
        for value in login.headers.get_list("set-cookie")
        if value.startswith("unifood_session=")
    )
    max_age = int(session_cookie.split("max-age=", maxsplit=1)[1].split(";", maxsplit=1)[0])
    assert 2_591_990 <= max_age <= 2_592_000
    with client._auth_test_session_factory() as db:
        record = db.scalar(select(SessionRecord))
        assert record is not None
        expires_at = record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        assert now + timedelta(days=29) < expires_at < now + timedelta(days=30, minutes=1)


def test_student_remembered_session_stays_persistent_after_password_change(auth_security_client) -> None:
    client = auth_security_client
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "recordarme-cambio@campus.edu",
            "display_name": "Estudiante PWA",
            "password": "ClaveCorrecta#2026",
        },
    )
    login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "recordarme-cambio@campus.edu",
            "password": "ClaveCorrecta#2026",
            "portal": "student",
            "remember_me": True,
        },
    )
    changed = client.post(
        "/api/v1/auth/change-password",
        headers={"X-CSRF-Token": login.json()["csrf_token"]},
        json={"current_password": "ClaveCorrecta#2026", "new_password": "ClaveNuevaSegura#2026"},
    )

    assert changed.status_code == 200
    session_cookie = next(
        value.lower()
        for value in changed.headers.get_list("set-cookie")
        if value.startswith("unifood_session=")
    )
    max_age = int(session_cookie.split("max-age=", maxsplit=1)[1].split(";", maxsplit=1)[0])
    assert 2_591_990 <= max_age <= 2_592_000
    with client._auth_test_session_factory() as db:
        record = db.scalar(select(SessionRecord).where(SessionRecord.revoked_at.is_(None)))
        assert record is not None
        expires_at = record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        assert expires_at > datetime.now(UTC) + timedelta(days=29)

def test_password_change_does_not_extend_a_regular_student_session_to_30_days(auth_security_client) -> None:
    client = auth_security_client
    credentials = register_and_login(client)
    changed = client.post(
        "/api/v1/auth/change-password",
        headers={"X-CSRF-Token": credentials["csrf_token"]},
        json={"current_password": credentials["password"], "new_password": "OtraClaveSegura#2026"},
    )

    assert changed.status_code == 200
    session_cookie = next(
        value.lower()
        for value in changed.headers.get_list("set-cookie")
        if value.startswith("unifood_session=")
    )
    max_age = int(session_cookie.split("max-age=", maxsplit=1)[1].split(";", maxsplit=1)[0])
    assert 28_700 <= max_age <= 28_800


def test_password_change_rotates_session_and_replaces_the_password(auth_security_client) -> None:
    client = auth_security_client
    credentials = register_and_login(client)
    old_session = client.cookies.get("unifood_session")
    changed = client.post(
        "/api/v1/auth/change-password",
        headers={"X-CSRF-Token": credentials["csrf_token"]},
        json={"current_password": credentials["password"], "new_password": "OtraClaveSegura#2026"},
    )
    assert changed.status_code == 200
    assert client.cookies.get("unifood_session") != old_session
    assert client.get("/api/v1/auth/me").status_code == 200

    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": changed.json()["csrf_token"]})
    old_login = client.post(
        "/api/v1/auth/login",
        json={"email": credentials["email"], "password": credentials["password"]},
    )
    new_login = client.post(
        "/api/v1/auth/login",
        json={"email": credentials["email"], "password": "OtraClaveSegura#2026"},
    )
    assert old_login.status_code == 401
    assert new_login.status_code == 200


def test_password_change_requires_csrf_and_current_password(auth_security_client) -> None:
    client = auth_security_client
    credentials = register_and_login(client)
    missing_csrf = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": credentials["password"], "new_password": "OtraClaveSegura#2026"},
    )
    assert missing_csrf.status_code == 403
    wrong_password = client.post(
        "/api/v1/auth/change-password",
        headers={"X-CSRF-Token": credentials["csrf_token"]},
        json={"current_password": "Incorrecta#2026", "new_password": "OtraClaveSegura#2026"},
    )
    assert wrong_password.status_code == 401


def test_account_deactivation_revokes_sessions_and_blocks_future_login(auth_security_client) -> None:
    client = auth_security_client
    credentials = register_and_login(client)
    response = client.post(
        "/api/v1/auth/deactivate",
        headers={"X-CSRF-Token": credentials["csrf_token"]},
        json={"password": credentials["password"]},
    )
    assert response.status_code == 204
    assert client.cookies.get("unifood_session") is None
    assert client.get("/api/v1/auth/me").status_code == 401
    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": credentials["email"], "password": credentials["password"]},
    )
    assert relogin.status_code == 401


def test_identity_lifecycle_is_audited_without_persisting_plain_credentials(auth_security_client) -> None:
    client = auth_security_client
    credentials = register_and_login(client)
    changed = client.post(
        "/api/v1/auth/change-password",
        headers={"X-CSRF-Token": credentials["csrf_token"]},
        json={"current_password": credentials["password"], "new_password": "OtraClaveSegura#2026"},
    )
    assert changed.status_code == 200
    with client._auth_test_session_factory() as db:
        events = db.scalars(select(AuthAuditEvent).order_by(AuthAuditEvent.created_at)).all()
        actions = {event.action for event in events}
        assert {"identity.registered", "identity.login_succeeded", "identity.password_changed"} <= actions
        assert all(credentials["email"] not in (event.subject_hash or "") for event in events)
        assert all(credentials["password"] not in str(event.details) for event in events)


def test_https_login_sets_secure_http_only_session_cookie(auth_security_client) -> None:
    with TestClient(app, base_url="https://testserver") as client:
        client.post(
            "/api/v1/auth/register",
            json={
                "email": "https@campus.edu",
                "display_name": "Cuenta HTTPS",
                "password": "ClaveCorrecta#2026",
            },
        )
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "https@campus.edu", "password": "ClaveCorrecta#2026"},
        )
    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(cookie.lower() for cookie in cookies if cookie.startswith("unifood_session="))
    csrf_cookie = next(cookie.lower() for cookie in cookies if cookie.startswith("unifood_csrf="))
    assert "; secure" in session_cookie
    assert "; httponly" in session_cookie
    assert "samesite=lax" in session_cookie
    assert "; secure" in csrf_cookie
