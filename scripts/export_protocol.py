#!/usr/bin/env python3
"""Export or verify the single-source EquityLens protocol artifacts.

Generates from the live FastAPI OpenAPI schema:
  1. contracts/openapi.json
  2. contracts/mcp-tools.json
  3. frontend/src/lib/protocol/generated.ts
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
OPENAPI_PATH = ROOT / "contracts" / "openapi.json"
MCP_MANIFEST_PATH = ROOT / "contracts" / "mcp-tools.json"
FRONTEND_PROTOCOL_PATH = (
    ROOT / "frontend" / "src" / "lib" / "protocol" / "generated.ts"
)

_FALLBACK_ENV: dict[str, str] = {
    "DEPLOYMENT_TARGET": "docker",
    "OBJECT_STORAGE_PROVIDER": "s3",
    "JOB_BACKEND": "rq",
    "DOCUMENT_PARSER": "local",
    "DATABASE_URL": "postgresql://app:app@localhost:5432/equitylens",
    "REDIS_URL": "redis://localhost:6379/0",
    "S3_ENDPOINT_URL": "http://localhost:9000",
    "S3_BUCKET": "filings",
    "S3_ACCESS_KEY_ID": "protocol-export",
    "S3_SECRET_ACCESS_KEY": "protocol-export",
    "SECRET_KEY_ACCESS_API": "p" * 32,
    "GUEST_SIGNING_SECRET": "g" * 32,
    "QUOTA_HASH_SECRET": "q" * 32,
    "GOOGLE_CLIENT_ID": "protocol-export-client",
    "OPENAI_API_KEY": "protocol-export-key",
    "FIRST_SUPERUSER": "admin@example.com",
    "FIRST_SUPERUSER_PASSWORD": "protocol-export-password",
    "FRONTEND_URL": "http://localhost:3000",
    "CORS_ORIGINS": "http://localhost:3000",
    "SEC_USER_AGENT": "EquityLens protocol-export admin@example.com",
}


def _load_openapi_schema() -> dict[str, Any]:
    for key, value in _FALLBACK_ENV.items():
        os.environ.setdefault(key, value)
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.main import create_app

    app = create_app()
    return app.openapi()


def _render_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _ts_type(schema: dict[str, Any], *, indent: int = 0) -> str:
    if not isinstance(schema, dict):
        return "unknown"
    if "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", maxsplit=1)[-1]
        return f'ApiSchemas[{json.dumps(name)}]'
    if "const" in schema:
        return json.dumps(schema["const"], ensure_ascii=False)
    if "enum" in schema:
        return " | ".join(
            json.dumps(item, ensure_ascii=False) for item in schema["enum"]
        )
    if "anyOf" in schema:
        parts = [_ts_type(branch, indent=indent) for branch in schema["anyOf"]]
        return " | ".join(dict.fromkeys(parts))
    if "oneOf" in schema:
        parts = [_ts_type(branch, indent=indent) for branch in schema["oneOf"]]
        return " | ".join(dict.fromkeys(parts))
    if "allOf" in schema:
        parts = [_ts_type(branch, indent=indent) for branch in schema["allOf"]]
        return " & ".join(dict.fromkeys(parts))

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return " | ".join(
            _ts_type({**schema, "type": branch}, indent=indent)
            for branch in schema_type
        )
    if schema_type == "null":
        return "null"
    if schema_type == "string":
        return "string"
    if schema_type in {"integer", "number"}:
        return "number"
    if schema_type == "boolean":
        return "boolean"
    if schema_type == "array":
        item_type = _ts_type(schema.get("items", {}), indent=indent)
        if " | " in item_type or " & " in item_type:
            return f"Array<({item_type})>"
        return f"{item_type}[]"
    if schema_type == "object" or "properties" in schema:
        props = schema.get("properties")
        if isinstance(props, dict) and props:
            required = set(schema.get("required") or [])
            pad = " " * (indent + 2)
            close_pad = " " * indent
            lines = ["{"]
            for key in sorted(props):
                optional = "" if key in required else "?"
                prop_ts = _ts_type(props[key], indent=indent + 2)
                lines.append(
                    f"{pad}{json.dumps(key)}{optional}: {prop_ts};"
                )
            lines.append(f"{close_pad}}}")
            return "\n".join(lines)
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            return f"Record<string, {_ts_type(additional, indent=indent)}>"
        return "Record<string, unknown>"
    return "unknown"


def render_frontend_protocol(
    openapi_schema: dict[str, Any],
    *,
    openapi_sha256: str,
) -> str:
    info = openapi_schema.get("info", {})
    api_version = str(info.get("x-api-version", ""))
    version_header = str(info.get("x-api-version-header", "EquityLens-Version"))
    supported_versions = list(info.get("x-supported-api-versions", []))
    schemas: dict[str, Any] = (
        openapi_schema.get("components", {}).get("schemas", {})
    )
    paths: dict[str, Any] = openapi_schema.get("paths", {})

    lines: list[str] = [
        "// AUTO-GENERATED from FastAPI OpenAPI schema by scripts/export_protocol.py.",
        (
            "// Do not edit by hand. Re-generate via: "
            "uv run --project backend python scripts/export_protocol.py --write"
        ),
        "",
        f"export const EQUITYLENS_API_VERSION = {json.dumps(api_version)} as const;",
        (
            "export const EQUITYLENS_API_VERSION_HEADER = "
            f"{json.dumps(version_header)} as const;"
        ),
        (
            "export const EQUITYLENS_SUPPORTED_API_VERSIONS = "
            f"{json.dumps(supported_versions)} as const;"
        ),
        (
            "export const EQUITYLENS_OPENAPI_SHA256 = "
            f"{json.dumps(openapi_sha256)} as const;"
        ),
        "",
        (
            "export type EquityLensApiVersion = "
            "(typeof EQUITYLENS_SUPPORTED_API_VERSIONS)[number];"
        ),
        "",
        "export interface ApiSchemas {",
    ]
    for name in sorted(schemas):
        ts = _ts_type(schemas[name], indent=2)
        lines.append(f"  {json.dumps(name)}: {ts};")
    lines.append("}")
    lines.append("")
    lines.append("export const API_ENDPOINTS = {")
    for path in sorted(paths):
        methods = sorted(
            method.upper()
            for method in paths[path]
            if method.lower() in {"get", "post", "put", "patch", "delete"}
        )
        lines.append(f"  {json.dumps(path)}: {json.dumps(methods)},")
    lines.append("} as const;")
    lines.append("")
    lines.append("export type ApiEndpointPath = keyof typeof API_ENDPOINTS;")
    lines.append("")
    return "\n".join(lines)


def build_artifacts() -> dict[Path, str]:
    openapi_schema = _load_openapi_schema()
    from app.mcp.protocol import build_mcp_manifest

    mcp_manifest = build_mcp_manifest(openapi_schema)
    frontend_ts = render_frontend_protocol(
        openapi_schema,
        openapi_sha256=str(mcp_manifest["openapi_sha256"]),
    )
    return {
        OPENAPI_PATH: _render_json(openapi_schema),
        MCP_MANIFEST_PATH: _render_json(mcp_manifest),
        FRONTEND_PROTOCOL_PATH: frontend_ts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Export or verify EquityLens single-source OpenAPI, MCP, "
            "and frontend protocol files."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--write",
        action="store_true",
        help="Write generated protocol artifacts to disk.",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Fail with exit code 1 if any committed protocol artifact drifted.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    artifacts = build_artifacts()
    drifted: list[str] = []
    written: list[str] = []

    for path, expected in artifacts.items():
        rel = str(path.relative_to(ROOT))
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != expected:
            drifted.append(rel)
            if args.write:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(expected, encoding="utf-8")
                written.append(rel)

    if args.check:
        status = "ok" if not drifted else "drifted"
        payload = {
            "status": status,
            "drifted": drifted,
            "remediation": (
                "uv run --project backend python scripts/export_protocol.py --write"
                if drifted
                else None
            ),
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        elif drifted:
            print("Protocol artifacts are out of sync:", file=sys.stderr)
            for item in drifted:
                print(f"  - {item}", file=sys.stderr)
            print(
                "Run: uv run --project backend python "
                "scripts/export_protocol.py --write",
                file=sys.stderr,
            )
        else:
            print("Protocol artifacts are in sync.")
        return 1 if drifted else 0

    payload = {
        "status": "written",
        "updated": written,
        "artifacts": [str(p.relative_to(ROOT)) for p in artifacts],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Exported {len(artifacts)} protocol artifacts "
            f"({len(written)} updated)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
