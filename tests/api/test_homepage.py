from fastapi.testclient import TestClient

from unifood.main import app


def test_root_starts_at_role_aware_login_with_local_assets() -> None:
    with TestClient(app) as client:
        page = client.get("/")
        stylesheet = client.get("/static/app.css")
        login_script = client.get("/static/login.js")

    assert page.status_code == 200
    assert "UniFood Campus" in page.text
    assert 'id="login-form"' in page.text
    assert "/static/app.css" in page.text
    assert "/static/login.js" in page.text
    assert "/static/app.js" not in page.text
    assert stylesheet.status_code == 200
    assert login_script.status_code == 200


def test_public_catalog_remains_available_at_dedicated_route() -> None:
    with TestClient(app) as client:
        page = client.get("/catalog")
        script = client.get("/static/app.js")

    assert page.status_code == 200
    assert 'id="menu"' in page.text
    assert "/static/app.js" in page.text
    assert script.status_code == 200
