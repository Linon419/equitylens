from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.core.api_versioning import API_VERSION_HEADER, LATEST_API_VERSION


@dataclass(frozen=True)
class McpOperationBinding:
    """Binds a fixed MCP tool name to an exact OpenAPI operation."""

    tool_name: str
    method: str
    openapi_path: str
    description: str


# Fixed public read-only MCP tool surface. Every parameter schema, enum, bound,
# and version pin is derived directly from the OpenAPI schema so REST and MCP
# cannot drift apart.
MCP_OPERATION_BINDINGS: tuple[McpOperationBinding, ...] = (
    McpOperationBinding(
        tool_name="equitylens_health",
        method="get",
        openapi_path="/api/v1/health/ready",
        description=(
            "Check EquityLens API readiness, active deployment target, "
            "and protocol version."
        ),
    ),
    McpOperationBinding(
        tool_name="equitylens_search_companies",
        method="get",
        openapi_path="/api/v1/companies/search",
        description="Search public US companies by ticker symbol or company name.",
    ),
    McpOperationBinding(
        tool_name="equitylens_get_company",
        method="get",
        openapi_path="/api/v1/companies/{symbol}",
        description="Fetch a company's core SEC/market profile by ticker symbol.",
    ),
    McpOperationBinding(
        tool_name="equitylens_get_market",
        method="get",
        openapi_path="/api/v1/companies/{symbol}/market",
        description=(
            "Fetch current price, valuation multiples, and freshness metadata "
            "for a company."
        ),
    ),
    McpOperationBinding(
        tool_name="equitylens_get_financials",
        method="get",
        openapi_path="/api/v1/companies/{symbol}/financials",
        description=(
            "Fetch four fiscal years plus TTM SEC XBRL financials for a company."
        ),
    ),
    McpOperationBinding(
        tool_name="equitylens_get_intelligence",
        method="get",
        openapi_path="/api/v1/companies/{symbol}/intelligence",
        description=(
            "Fetch the cached, evidence-cited key-business research snapshot "
            "for a company."
        ),
    ),
    McpOperationBinding(
        tool_name="equitylens_get_supply_chain_graph",
        method="get",
        openapi_path="/api/v1/companies/{symbol}/supply-chain-graph",
        description=(
            "Fetch the cached supply-chain relationship graph and citations "
            "for a company."
        ),
    ),
)

_BINDINGS_BY_NAME: dict[str, McpOperationBinding] = {
    binding.tool_name: binding for binding in MCP_OPERATION_BINDINGS
}


def canonical_openapi_sha256(openapi_schema: dict[str, Any]) -> str:
    encoded = json.dumps(
        openapi_schema,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_param_schema(
    param: dict[str, Any],
    openapi_schema: dict[str, Any],
) -> dict[str, Any]:
    raw_schema = dict(param.get("schema") or {"type": "string"})
    if "$ref" in raw_schema:
        ref_name = str(raw_schema["$ref"]).rsplit("/", maxsplit=1)[-1]
        resolved = (
            openapi_schema.get("components", {})
            .get("schemas", {})
            .get(ref_name, {})
        )
        raw_schema = dict(resolved)

    normalized: dict[str, Any] = {}
    if "anyOf" in raw_schema:
        non_null = [
            branch
            for branch in raw_schema["anyOf"]
            if branch.get("type") != "null"
        ]
        if len(non_null) == 1:
            raw_schema = {**raw_schema, **non_null[0]}
            raw_schema.pop("anyOf", None)

    for key in (
        "type",
        "enum",
        "default",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "pattern",
        "format",
    ):
        if key in raw_schema:
            normalized[key] = raw_schema[key]

    if "type" not in normalized:
        normalized["type"] = "string"
    if param.get("description"):
        normalized["description"] = param["description"]
    elif raw_schema.get("title"):
        normalized["description"] = f"{raw_schema['title']} ({param['in']} parameter)"
    return normalized


def build_mcp_manifest(openapi_schema: dict[str, Any]) -> dict[str, Any]:
    """Derive the complete MCP tool manifest directly from an OpenAPI schema."""
    paths = openapi_schema.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("OpenAPI schema is missing paths")

    api_version = (
        openapi_schema.get("info", {}).get("x-api-version")
        or LATEST_API_VERSION
    )
    tools: list[dict[str, Any]] = []

    for binding in MCP_OPERATION_BINDINGS:
        path_item = paths.get(binding.openapi_path)
        if not isinstance(path_item, dict):
            raise ValueError(
                f"MCP tool {binding.tool_name!r} references missing OpenAPI path "
                f"{binding.openapi_path!r}"
            )
        operation = path_item.get(binding.method)
        if not isinstance(operation, dict):
            raise ValueError(
                f"MCP tool {binding.tool_name!r} references missing OpenAPI operation "
                f"{binding.method.upper()} {binding.openapi_path}"
            )

        properties: dict[str, Any] = {}
        required: list[str] = []
        path_params: list[str] = []
        query_params: list[str] = []

        for param in operation.get("parameters", []):
            location = param.get("in")
            name = param.get("name")
            if location not in {"path", "query"} or not isinstance(name, str):
                continue
            properties[name] = _normalize_param_schema(param, openapi_schema)
            if param.get("required"):
                required.append(name)
            if location == "path":
                path_params.append(name)
            else:
                query_params.append(name)

        tools.append(
            {
                "name": binding.tool_name,
                "description": binding.description,
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                "annotations": {
                    "readOnlyHint": True,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "x-protocol": {
                    "method": binding.method.upper(),
                    "path": binding.openapi_path,
                    "pathParams": path_params,
                    "queryParams": query_params,
                    "apiVersionHeader": API_VERSION_HEADER,
                    "apiVersion": api_version,
                },
            }
        )

    return {
        "protocol": "mcp",
        "api_version": api_version,
        "api_version_header": API_VERSION_HEADER,
        "openapi_sha256": canonical_openapi_sha256(openapi_schema),
        "tools": tools,
    }


def validate_tool_arguments(
    tool_def: dict[str, Any],
    raw_arguments: Any,
) -> dict[str, Any]:
    """Fail-closed argument validator backed by the OpenAPI-derived inputSchema."""
    if raw_arguments is None:
        arguments: dict[str, Any] = {}
    elif isinstance(raw_arguments, dict):
        arguments = dict(raw_arguments)
    else:
        raise ValueError("Tool arguments must be a JSON object")

    schema = tool_def["inputSchema"]
    properties: dict[str, Any] = schema.get("properties", {})
    required: list[str] = schema.get("required", [])

    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise ValueError(f"Unknown argument(s): {', '.join(unknown)}")

    validated: dict[str, Any] = {}
    for name in required:
        if name not in arguments or arguments[name] is None:
            raise ValueError(f"Missing required argument: {name}")

    for name, value in arguments.items():
        if value is None:
            continue
        prop = properties[name]
        expected_type = prop.get("type", "string")
        if expected_type == "string":
            if not isinstance(value, str):
                raise ValueError(f"Argument {name!r} must be a string")
            cleaned = value.strip()
            if name in required and not cleaned:
                raise ValueError(f"Argument {name!r} must not be empty")
            max_len = prop.get("maxLength")
            if isinstance(max_len, int) and len(cleaned) > max_len:
                raise ValueError(
                    f"Argument {name!r} exceeds maxLength {max_len}"
                )
            min_len = prop.get("minLength")
            if isinstance(min_len, int) and len(cleaned) < min_len:
                raise ValueError(
                    f"Argument {name!r} is shorter than minLength {min_len}"
                )
            value = cleaned
        elif expected_type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"Argument {name!r} must be an integer")
        elif expected_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"Argument {name!r} must be a number")
        elif expected_type == "boolean" and not isinstance(value, bool):
            raise ValueError(f"Argument {name!r} must be a boolean")

        allowed = prop.get("enum")
        if allowed is not None and value not in allowed:
            raise ValueError(
                f"Argument {name!r} must be one of {allowed!r}, got {value!r}"
            )
        validated[name] = value

    return validated


def build_http_request_parts(
    tool_def: dict[str, Any],
    arguments: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    proto = tool_def["x-protocol"]
    path = str(proto["path"])
    for param in proto["pathParams"]:
        encoded = quote(str(arguments[param]), safe="")
        path = path.replace(f"{{{param}}}", encoded)
    query = {
        param: arguments[param]
        for param in proto["queryParams"]
        if param in arguments
    }
    return str(proto["method"]), path, query


def binding_for_tool(tool_name: str) -> McpOperationBinding | None:
    return _BINDINGS_BY_NAME.get(tool_name)
