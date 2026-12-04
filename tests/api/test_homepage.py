from fastapi.testclient import TestClient

from unifood.main import app


def test_homepage_and_local_assets_are_served_without_remote_dependencies() -> None:
    with TestClient(app) as client:
        page = client.get("/")
        stylesheet = client.get("/static/app.css")
        script = client.get("/static/app.js")

    assert page.status_code == 200
    assert "UniFood Campus" in page.text
    assert "/static/app.css" in page.text
    assert "/static/app.js" in page.text
    assert stylesheet.status_code == 200
    assert script.status_code == 200
