from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from unifood.main import app
from unifood.persistence.database import get_db
from unifood.persistence.models import Base
from unifood.processor import authentication_service


@pytest.fixture()
def auth_client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_db():
        with TestSession() as db:
            yield db

    monkeypatch.setattr(authentication_service, "set_rls_context", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_registration_login_me_and_logout(auth_client) -> None:
    client = auth_client
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Estudiante@Campus.edu ",
            "display_name": "Estudiante U",
            "password": "UnaClaveLarga#2026",
        },
    )

    assert registration.status_code == 201
    assert registration.json()["email"] == "estudiante@campus.edu"
    assert "password" not in registration.json()
    assert "password_hash" not in registration.json()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "ESTUDIANTE@CAMPUS.EDU", "password": "UnaClaveLarga#2026"},
    )
    assert login.status_code == 200
    assert client.cookies.get("unifood_session")
    assert login.headers.get("set-cookie", "").lower().find("httponly") >= 0

    identity = client.get("/api/v1/auth/me")
    assert identity.status_code == 200
    assert identity.json()["email"] == "estudiante@campus.edu"
    assert identity.json()["role"] == "student"

    logout = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": login.json()["csrf_token"]},
    )
    assert logout.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_returns_the_same_generic_error_for_unknown_email_or_wrong_password(auth_client) -> None:
    client = auth_client
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "missing@campus.edu", "password": "UnaClaveLarga#2026"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Correo o contraseña incorrectos."


def test_admin_catalog_pages_return_html_for_unauthorized_and_forbidden_users(auth_client) -> None:
    client = auth_client
    paths = ("/business/catalog", "/platform/catalog")

    for path in paths:
        anonymous = client.get(path)
        assert anonymous.status_code == 401
        assert anonymous.headers["content-type"].startswith("text/html")

    client.post(
        "/api/v1/auth/register",
        json={
            "email": "page-student@campus.edu",
            "display_name": "Estudiante",
            "password": "UnaClaveLarga#2026",
        },
    )
    client.post(
        "/api/v1/auth/login",
        json={"email": "page-student@campus.edu", "password": "UnaClaveLarga#2026"},
    )

    for path in paths:
        forbidden = client.get(path)
        assert forbidden.status_code == 403
        assert forbidden.headers["content-type"].startswith("text/html")
