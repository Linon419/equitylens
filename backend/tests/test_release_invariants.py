"""Executable zero-rules release invariants.

Instead of relying on written prose rules or human checklists, every release
contract is enforced directly as code here. Any failure prints the exact
remediation command or violating artifact.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml
from fastapi.routing import APIRoute

from app.app import app
from app.core.api_versioning import (
    API_VERSION_HEADER,
    API_VERSION_PATTERN,
    API_VERSIONS,
    DEFAULT_API_VERSION,
    LATEST_API_VERSION,
    SUPPORTED_API_VERSIONS,
)
from app.mcp.protocol import (
    MCP_OPERATION_BINDINGS,
    build_mcp_manifest,
    canonical_openapi_sha256,
)

ROOT = Path(__file__).resolve().parents[2]
OPENAPI_FILE = ROOT / "contracts" / "openapi.json"
MCP_MANIFEST_FILE = ROOT / "contracts" / "mcp-tools.json"
FRONTEND_PROTOCOL_FILE = (
    ROOT / "frontend" / "src" / "lib" / "protocol" / "generated.ts"
)
MIGRATIONS_DIR = ROOT / "backend" / "app" / "migrations" / "versions"

# Routes that intentionally stream SSE or return 204 No Content instead of a
# single JSON Pydantic response_model.
NON_JSON_ROUTES: set[tuple[str, str]] = {
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/conversations/{conversation_id}/messages"),
    (
        "POST",
        "/api/v1/conversations/{conversation_id}/messages/{assistant_message_id}/retry",
    ),
}

# Historical migrations predating blue/green expand-contract enforcement.
PRE_BLUE_GREEN_MIGRATIONS: set[str] = {
    "20260713_0001_initial_equity_research_schema.py",
    "20260713_0002_auth_sessions_and_watchlist.py",
    "20260714_0003_agentic_supply_chain_graph.py",
    "20260714_0004_company_research_chat.py",
    "20260715_0005_chat_embedding_2048_halfvec.py",
    "20260716_0006_incremental_filing_support.py",
}


def test_stripe_api_version_registry_is_strictly_ordered_and_consistent() -> None:
    assert len(API_VERSIONS) >= 2
    versions = [spec.version for spec in API_VERSIONS]
    for version in versions:
        assert API_VERSION_PATTERN.fullmatch(version), (
            f"API version {version!r} must use YYYY-MM-DD format"
        )
    assert versions == sorted(versions), "API_VERSIONS must be strictly ascending"
    assert len(set(versions)) == len(versions), "Duplicate API version detected"
    assert DEFAULT_API_VERSION == LATEST_API_VERSION
    assert versions[-1] == DEFAULT_API_VERSION
    assert tuple(versions) == SUPPORTED_API_VERSIONS


def test_single_source_protocol_artifacts_have_zero_drift() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "export_protocol.py"),
            "--check",
            "--json",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (
        "Protocol drift detected between FastAPI OpenAPI, MCP manifest, and "
        "frontend generated types.\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}\n"
        "Fix with: uv run --project backend python scripts/export_protocol.py --write"
    )


def test_frontend_mcp_and_openapi_pin_identical_version_and_checksum() -> None:
    openapi = json.loads(OPENAPI_FILE.read_text(encoding="utf-8"))
    mcp = json.loads(MCP_MANIFEST_FILE.read_text(encoding="utf-8"))
    frontend_ts = FRONTEND_PROTOCOL_FILE.read_text(encoding="utf-8")

    expected_sha = canonical_openapi_sha256(openapi)
    assert openapi["info"]["x-api-version"] == LATEST_API_VERSION
    assert openapi["info"]["x-api-version-header"] == API_VERSION_HEADER
    assert mcp["api_version"] == LATEST_API_VERSION
    assert mcp["openapi_sha256"] == expected_sha
    assert f'EQUITYLENS_API_VERSION = "{LATEST_API_VERSION}"' in frontend_ts
    assert f'EQUITYLENS_API_VERSION_HEADER = "{API_VERSION_HEADER}"' in frontend_ts
    assert f'EQUITYLENS_OPENAPI_SHA256 = "{expected_sha}"' in frontend_ts


def test_every_public_api_route_declares_a_typed_contract() -> None:
    violations: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if not route.path.startswith("/api/v1/"):
            continue
        for method in sorted(route.methods or ()):
            if method in {"HEAD", "OPTIONS"}:
                continue
            if (method, route.path) in NON_JSON_ROUTES:
                continue
            if route.response_model is None:
                violations.append(f"{method} {route.path} ({route.name})")
    assert not violations, (
        "Public API routes missing explicit response_model (add a Pydantic model "
        "or register intentional streaming/204 route in NON_JSON_ROUTES): "
        f"{violations}"
    )


def test_every_mcp_tool_maps_1_to_1_onto_openapi_operations() -> None:
    openapi = json.loads(OPENAPI_FILE.read_text(encoding="utf-8"))
    derived = build_mcp_manifest(openapi)
    committed = json.loads(MCP_MANIFEST_FILE.read_text(encoding="utf-8"))
    assert derived == committed

    tool_names = [tool["name"] for tool in committed["tools"]]
    assert len(tool_names) == len(set(tool_names)) == len(MCP_OPERATION_BINDINGS)
    for tool in committed["tools"]:
        proto = tool["x-protocol"]
        operation = openapi["paths"][proto["path"]][proto["method"].lower()]
        openapi_params = {
            param["name"]
            for param in operation.get("parameters", [])
            if param.get("in") in {"path", "query"}
        }
        mcp_params = set(tool["inputSchema"]["properties"])
        assert mcp_params == openapi_params, (
            f"MCP tool {tool['name']} parameters {mcp_params} diverged from "
            f"OpenAPI {proto['method']} {proto['path']} parameters {openapi_params}"
        )
        assert tool["inputSchema"]["additionalProperties"] is False


def test_new_alembic_migrations_follow_blue_green_expand_contract() -> None:
    """New migrations must remain compatible with the running blue/green slot."""
    destructive_patterns = (
        r"\bop\.drop_table\(",
        r"\bop\.drop_column\(",
        r"\bDROP\s+TABLE\b",
        r"\bDROP\s+COLUMN\b",
    )
    violations: list[str] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.py")):
        if path.name in PRE_BLUE_GREEN_MIGRATIONS:
            continue
        content = path.read_text(encoding="utf-8")
        # Check only the upgrade() body; downgrade() may drop newly added objects.
        upgrade_body = content.split("def downgrade(", maxsplit=1)[0]
        if "# expand-contract: verified-two-phase" in upgrade_body:
            continue
        for pattern in destructive_patterns:
            if re.search(pattern, upgrade_body, flags=re.IGNORECASE):
                violations.append(f"{path.name}: matches {pattern}")
    assert not violations, (
        "Destructive DDL detected in blue/green upgrade() path. Split into "
        "expand/contract phases or annotate `# expand-contract: verified-two-phase`: "
        f"{violations}"
    )


def test_public_scripts_have_fixed_cli_and_valid_syntax() -> None:
    shell_scripts = [
        ROOT / "scripts" / "smoke.sh",
        ROOT / "deploy" / "vps" / "deploy.sh",
        ROOT / "deploy" / "vps" / "backup-postgres.sh",
    ]
    for script in shell_scripts:
        assert script.exists(), f"Missing script: {script}"
        assert os.access(script, os.X_OK), f"Script must be executable: {script}"
        shell = "bash" if script.name == "smoke.sh" else "sh"
        syntax = subprocess.run(
            [shell, "-n", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert syntax.returncode == 0, (
            f"Shell syntax error in {script}: {syntax.stderr}"
        )

    cli_help_targets = [
        [str(ROOT / "scripts" / "smoke.sh"), "--help"],
        [str(ROOT / "deploy" / "vps" / "deploy.sh"), "--help"],
        [sys.executable, str(ROOT / "scripts" / "export_protocol.py"), "--help"],
        [sys.executable, str(ROOT / "scripts" / "run_mcp.py"), "--help"],
        [sys.executable, str(ROOT / "scripts" / "release.py"), "--help"],
    ]
    for cmd in cli_help_targets:
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"Fixed CLI --help failed for {cmd}: {res.stderr}"


def test_blue_green_deployment_and_ci_release_workflows_are_self_consistent() -> None:
    vps_compose = yaml.safe_load(
        (ROOT / "deploy" / "vps" / "docker-compose.yml").read_text(encoding="utf-8")
    )
    services = vps_compose["services"]
    expected_services = {
        "postgres",
        "redis",
        "migrate",
        "api-blue",
        "worker-blue",
        "api-green",
        "worker-green",
        "caddy",
    }
    assert expected_services <= set(services)
    assert services["api-blue"]["ports"] != services["api-green"]["ports"]

    caddyfile = (ROOT / "deploy" / "vps" / "Caddyfile").read_text(encoding="utf-8")
    assert "import /etc/caddy/state/upstream.caddy" in caddyfile

    deploy_sh = (ROOT / "deploy" / "vps" / "deploy.sh").read_text(encoding="utf-8")
    assert '[ "$ROLLBACK" != "true" ] && [ -f "$OPENAPI_FILE" ]' in deploy_sh

    ci_path = ROOT / ".github" / "workflows" / "ci.yml"
    ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert {"changes", "invariants", "backend", "frontend", "e2e"} <= set(ci["jobs"])
    frontend_steps = "\n".join(
        step.get("run", "") for step in ci["jobs"]["frontend"]["steps"]
    )
    assert "lint:fast" in frontend_steps
    assert "typecheck" in frontend_steps

    backend_steps = "\n".join(
        step.get("run", "") for step in ci["jobs"]["backend"]["steps"]
    )
    assert "pytest -ra -m postgres" in backend_steps
    assert "tests/migrations/test_migrations.py" not in backend_steps

    release = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    )
    assert {"tag-and-release", "blue-green-deploy"} <= set(release["jobs"])
