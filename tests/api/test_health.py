from fastapi.testclient import TestClient

from unifood.main import app


def test_health_endpoint_reports_service_ready() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "unifood-campus"}
