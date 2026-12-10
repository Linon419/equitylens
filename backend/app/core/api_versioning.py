from __future__ import annotations

import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders

API_VERSION_HEADER = "EquityLens-Version"
API_LATEST_VERSION_HEADER = "EquityLens-Latest-Version"
API_VERSION_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class UnsupportedApiVersionError(Exception):
    def __init__(
        self,
        requested_version: str,
        supported_versions: tuple[str, ...],
    ) -> None:
        self.requested_version = requested_version
        self.supported_versions = supported_versions
        super().__init__(
            f"Unsupported {API_VERSION_HEADER}: {requested_version!r}. "
            f"Supported versions: {', '.join(supported_versions)}"
        )


@dataclass(frozen=True)
class ResponseTransform:
    """Single Stripe-style backward-compatibility transform for one version gate."""

    name: str
    path_prefixes: tuple[str, ...]
    apply: Callable[[Any], Any]


@dataclass(frozen=True)
class ApiVersionSpec:
    """Immutable definition of one dated API contract release."""

    version: str
    summary: str
    deprecated: bool = False
    sunset: str | None = None
    backward_transforms: tuple[ResponseTransform, ...] = ()


def _strip_health_api_version(payload: Any) -> Any:
    if isinstance(payload, dict) and "api_version" in payload:
        updated = dict(payload)
        updated.pop("api_version", None)
        return updated
    return payload


# Ordered strictly ascending by release date (oldest -> latest), matching Stripe's
# rolling version-gate model: each newer version carries the backward transforms
# needed to step down one version to its predecessor.
API_VERSIONS: tuple[ApiVersionSpec, ...] = (
    ApiVersionSpec(
        version="2026-07-13",
        summary="Initial Phase 2 public company research contract.",
        deprecated=True,
        sunset="Thu, 31 Dec 2026 23:59:59 GMT",
    ),
    ApiVersionSpec(
        version="2026-07-15",
        summary=(
            "Current stable contract: readiness includes api_version and all "
            "REST/MCP/BFF surfaces pin explicit dated protocol versions."
        ),
        backward_transforms=(
            ResponseTransform(
                name="strip_readiness_api_version",
                path_prefixes=("/api/v1/health/ready",),
                apply=_strip_health_api_version,
            ),
        ),
    ),
)

SUPPORTED_API_VERSIONS: tuple[str, ...] = tuple(
    spec.version for spec in API_VERSIONS
)
LATEST_API_VERSION: str = API_VERSIONS[-1].version
DEFAULT_API_VERSION: str = LATEST_API_VERSION
_VERSION_MAP: dict[str, ApiVersionSpec] = {
    spec.version: spec for spec in API_VERSIONS
}
_VERSION_INDEX: dict[str, int] = {
    spec.version: idx for idx, spec in enumerate(API_VERSIONS)
}


def resolve_api_version(raw_header: str | None) -> ApiVersionSpec:
    if raw_header is None or not raw_header.strip():
        return _VERSION_MAP[DEFAULT_API_VERSION]
    candidate = raw_header.strip()
    if not API_VERSION_PATTERN.fullmatch(candidate):
        raise UnsupportedApiVersionError(candidate, SUPPORTED_API_VERSIONS)
    spec = _VERSION_MAP.get(candidate)
    if spec is None:
        raise UnsupportedApiVersionError(candidate, SUPPORTED_API_VERSIONS)
    return spec


def downgrade_response_payload(
    path: str,
    payload: Any,
    *,
    target_version: str,
) -> Any:
    """Step a response payload backward from LATEST_API_VERSION to target_version."""
    if target_version not in _VERSION_INDEX:
        raise UnsupportedApiVersionError(target_version, SUPPORTED_API_VERSIONS)
    target_index = _VERSION_INDEX[target_version]
    latest_index = len(API_VERSIONS) - 1
    if target_index == latest_index:
        return payload

    current = deepcopy(payload)
    for idx in range(latest_index, target_index, -1):
        spec = API_VERSIONS[idx]
        for transform in spec.backward_transforms:
            if any(path.startswith(prefix) for prefix in transform.path_prefixes):
                current = transform.apply(current)
    return current


def apply_version_headers(headers: MutableHeaders, spec: ApiVersionSpec) -> None:
    headers[API_VERSION_HEADER] = spec.version
    headers[API_LATEST_VERSION_HEADER] = LATEST_API_VERSION
    if spec.deprecated:
        headers["Deprecation"] = "true"
    if spec.sunset is not None:
        headers["Sunset"] = spec.sunset


def _is_versioned_api_path(path: str, api_prefix: str) -> bool:
    if not path.startswith(api_prefix):
        return False
    return path not in {
        f"{api_prefix}/openapi.json",
        f"{api_prefix}/docs",
        f"{api_prefix}/redoc",
    }


def _build_versioned_openapi(app: FastAPI) -> dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=LATEST_API_VERSION,
        routes=app.routes,
    )
    info = schema.setdefault("info", {})
    info["x-api-version"] = LATEST_API_VERSION
    info["x-api-version-header"] = API_VERSION_HEADER
    info["x-supported-api-versions"] = list(SUPPORTED_API_VERSIONS)
    info["x-version-changelog"] = [
        {
            "version": spec.version,
            "summary": spec.summary,
            "deprecated": spec.deprecated,
            "sunset": spec.sunset,
        }
        for spec in API_VERSIONS
    ]
    components = schema.setdefault("components", {})
    parameters = components.setdefault("parameters", {})
    parameters["ApiVersionHeader"] = {
        "name": API_VERSION_HEADER,
        "in": "header",
        "required": False,
        "description": (
            "Stripe-style dated API contract version (YYYY-MM-DD). "
            f"Defaults to {DEFAULT_API_VERSION}. Unknown versions return 400."
        ),
        "schema": {
            "type": "string",
            "enum": list(SUPPORTED_API_VERSIONS),
            "default": DEFAULT_API_VERSION,
        },
    }
    app.openapi_schema = schema
    return app.openapi_schema


def install_api_versioning(app: FastAPI, *, api_prefix: str) -> None:
    """Install Stripe-style date-versioning middleware and OpenAPI metadata."""

    @app.middleware("http")
    async def api_version_middleware(request: Request, call_next):
        if not _is_versioned_api_path(request.url.path, api_prefix):
            return await call_next(request)

        try:
            spec = resolve_api_version(request.headers.get(API_VERSION_HEADER))
        except UnsupportedApiVersionError as error:
            request_id = getattr(request.state, "request_id", "")
            response = JSONResponse(
                status_code=400,
                content={
                    "code": "UNSUPPORTED_API_VERSION",
                    "detail": str(error),
                    "requested_version": error.requested_version,
                    "supported_versions": list(error.supported_versions),
                    "latest_version": LATEST_API_VERSION,
                    "request_id": request_id,
                },
            )
            response.headers[API_LATEST_VERSION_HEADER] = LATEST_API_VERSION
            if request_id:
                response.headers["x-request-id"] = request_id
            return response

        request.state.api_version = spec.version
        response = await call_next(request)

        content_type = response.headers.get("content-type", "")
        is_sse = content_type.startswith("text/event-stream")
        is_json = "application/json" in content_type

        if spec.version != LATEST_API_VERSION and is_json and not is_sse:
            body_chunks = [chunk async for chunk in response.body_iterator]
            raw_body = b"".join(body_chunks)
            transformed_body = raw_body
            if raw_body:
                try:
                    parsed = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    parsed = None
                if parsed is not None:
                    downgraded = downgrade_response_payload(
                        request.url.path,
                        parsed,
                        target_version=spec.version,
                    )
                    transformed_body = json.dumps(
                        downgraded,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ).encode("utf-8")
            rebuilt = Response(
                content=transformed_body,
                status_code=response.status_code,
                media_type=response.media_type,
            )
            rebuilt.raw_headers = [
                (name, value)
                for name, value in response.raw_headers
                if name.lower() != b"content-length"
            ]
            rebuilt.headers["content-length"] = str(len(transformed_body))
            apply_version_headers(rebuilt.headers, spec)
            return rebuilt

        apply_version_headers(response.headers, spec)
        return response

    app.openapi = lambda: _build_versioned_openapi(app)  # type: ignore[method-assign]
