from fastapi.testclient import TestClient

from app.app import app
from app.core.api_versioning import (
    API_LATEST_VERSION_HEADER,
    API_VERSION_HEADER,
    LATEST_API_VERSION,
)

client = TestClient(app)


def test_liveness() -> None:
    response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers[API_VERSION_HEADER] == LATEST_API_VERSION
    assert response.headers[API_LATEST_VERSION_HEADER] == LATEST_API_VERSION


def test_health_alias_supports_shared_smoke_checks() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_exposes_active_profile() -> None:
    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "deployment_target": "docker",
        "api_version": LATEST_API_VERSION,
    }
