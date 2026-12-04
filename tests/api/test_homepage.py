from fastapi.testclient import TestClient

from unifood.main import app


def test_root_opens_student_portal_with_installable_pwa_shell() -> None:
    with TestClient(app) as client:
        root = client.get("/", follow_redirects=False)
        page = client.get("/estudiantes/")
        stylesheet = client.get("/static/app.css")
        student_script = client.get("/static/app.js")
        pwa_script = client.get("/static/student-pwa.js")
        manifest = client.get("/estudiantes/manifest.webmanifest")
        service_worker = client.get("/estudiantes/service-worker.js")
        icons = [
            client.get(icon["src"])
            for icon in manifest.json().get("icons", [])
        ] if manifest.status_code == 200 else []

    assert root.status_code == 307
    assert root.headers["location"] == "/estudiantes/"
    assert page.status_code == 200
    assert 'id="auth-form"' in page.text
    assert 'id="menu"' in page.text
    assert page.text.index('id="account"') < page.text.index('id="menu"')
    assert '/estudiantes/manifest.webmanifest' in page.text
    assert '/static/student-pwa.js' in page.text
    assert stylesheet.status_code == 200
    assert student_script.status_code == 200
    assert pwa_script.status_code == 200
    assert manifest.status_code == 200
    assert manifest.json()["start_url"] == "/estudiantes/"
    assert manifest.json()["scope"] == "/estudiantes/"
    assert service_worker.status_code == 200
    assert service_worker.headers["service-worker-allowed"] == "/estudiantes/"
    assert len(icons) >= 2
    assert all(icon.status_code == 200 for icon in icons)


def test_employee_entry_routes_show_staff_login_and_link_to_student_portal() -> None:
    with TestClient(app) as client:
        employee = client.get("/empleados")
        restaurants = client.get("/restaurantes")
        legacy_login = client.get("/login")

    for page in (employee, restaurants, legacy_login):
        assert page.status_code == 200
        assert 'id="login-form"' in page.text
        assert '/estudiantes/' in page.text
        assert 'class="login-role-item"><span>Estudiantes</span>' not in page.text


def test_public_catalog_remains_available_at_dedicated_route() -> None:
    with TestClient(app) as client:
        page = client.get("/catalog")
        script = client.get("/static/app.js")

    assert page.status_code == 200
    assert 'id="menu"' in page.text
    assert "/static/app.js" in page.text
    assert script.status_code == 200
