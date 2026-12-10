import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from app.app import app
from app.core.api_versioning import (
    API_LATEST_VERSION_HEADER,
    API_VERSION_HEADER,
    API_VERSIONS,
    LATEST_API_VERSION,
    SUPPORTED_API_VERSIONS,
    UnsupportedApiVersionError,
    downgrade_response_payload,
    install_api_versioning,
    resolve_api_version,
)

client = TestClient(app)


def test_default_request_pins_latest_stripe_style_version() -> None:
    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.headers[API_VERSION_HEADER] == LATEST_API_VERSION
    assert response.headers[API_LATEST_VERSION_HEADER] == LATEST_API_VERSION
    assert "Deprecation" not in response.headers
    assert response.json()["api_version"] == LATEST_API_VERSION


def test_legacy_version_header_applies_downgrade_and_deprecation_headers() -> None:
    response = client.get(
        "/api/v1/health/ready",
        headers={API_VERSION_HEADER: "2026-07-13"},
    )

    assert response.status_code == 200
    assert response.headers[API_VERSION_HEADER] == "2026-07-13"
    assert response.headers[API_LATEST_VERSION_HEADER] == LATEST_API_VERSION
    assert response.headers["Deprecation"] == "true"
    assert "Sunset" in response.headers
    assert response.json() == {
        "status": "ready",
        "deployment_target": "docker",
    }


@pytest.mark.parametrize("bad_version", ["2020-01-01", "v1", "not-a-date"])
def test_unknown_or_malformed_version_fails_closed_with_400(bad_version: str) -> None:
    response = client.get(
        "/api/v1/health/ready",
        headers={API_VERSION_HEADER: bad_version},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "UNSUPPORTED_API_VERSION"
    assert body["requested_version"] == bad_version
    assert body["supported_versions"] == list(SUPPORTED_API_VERSIONS)
    assert body["latest_version"] == LATEST_API_VERSION
    assert response.headers[API_LATEST_VERSION_HEADER] == LATEST_API_VERSION


def test_resolve_and_downgrade_helpers_enforce_version_registry() -> None:
    assert resolve_api_version(None).version == LATEST_API_VERSION
    assert resolve_api_version("  ").version == LATEST_API_VERSION
    assert resolve_api_version(API_VERSIONS[0].version).deprecated is True

    payload = {
        "status": "ready",
        "deployment_target": "docker",
        "api_version": LATEST_API_VERSION,
    }
    assert (
        downgrade_response_payload(
            "/api/v1/health/ready",
            payload,
            target_version=LATEST_API_VERSION,
        )
        == payload
    )
    assert downgrade_response_payload(
        "/api/v1/health/ready",
        payload,
        target_version="2026-07-13",
    ) == {
        "status": "ready",
        "deployment_target": "docker",
    }

    with pytest.raises(UnsupportedApiVersionError):
        downgrade_response_payload(
            "/api/v1/health/ready",
            payload,
            target_version="2099-01-01",
        )


def test_openapi_schema_advertises_version_metadata() -> None:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    info = schema["info"]
    assert info["version"] == LATEST_API_VERSION
    assert info["x-api-version"] == LATEST_API_VERSION
    assert info["x-api-version-header"] == API_VERSION_HEADER
    assert info["x-supported-api-versions"] == list(SUPPORTED_API_VERSIONS)
    assert "ApiVersionHeader" in schema["components"]["parameters"]


def test_downgrade_preserves_duplicate_headers_and_edge_bodies() -> None:
    test_app = FastAPI()
    install_api_versioning(test_app, api_prefix="/api/v1")

    @test_app.get("/api/v1/cookies")
    async def cookies_endpoint() -> Response:
        response = Response(
            content=b'{"ok":true}',
            media_type="application/json",
        )
        response.set_cookie("a", "1")
        response.set_cookie("b", "2")
        return response

    @test_app.get("/api/v1/empty-json")
    async def empty_json_endpoint() -> Response:
        return Response(content=b"", status_code=200, media_type="application/json")

    @test_app.get("/api/v1/invalid-json")
    async def invalid_json_endpoint() -> Response:
        return Response(
            content=b"{not-valid-json",
            status_code=200,
            media_type="application/json",
        )

    local_client = TestClient(test_app)

    cookie_res = local_client.get(
        "/api/v1/cookies",
        headers={API_VERSION_HEADER: "2026-07-13"},
    )
    assert cookie_res.status_code == 200
    assert len(cookie_res.headers.get_list("set-cookie")) == 2
    assert cookie_res.headers[API_VERSION_HEADER] == "2026-07-13"

    empty_res = local_client.get(
        "/api/v1/empty-json",
        headers={API_VERSION_HEADER: "2026-07-13"},
    )
    assert empty_res.status_code == 200
    assert empty_res.content == b""
    assert empty_res.headers["content-length"] == "0"

    invalid_res = local_client.get(
        "/api/v1/invalid-json",
        headers={API_VERSION_HEADER: "2026-07-13"},
    )
    assert invalid_res.status_code == 200
    assert invalid_res.content == b"{not-valid-json"
    assert invalid_res.headers[API_VERSION_HEADER] == "2026-07-13"
