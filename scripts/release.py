#!/usr/bin/env python3
"""Self-enforcing release gate and automatic tagger for EquityLens.

Runs executable code invariants (zero manual checklist), computes the next
release tag, and creates an annotated Git tag carrying the pinned Stripe-style
API version and canonical OpenAPI SHA-256 checksum.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = ROOT / "contracts" / "openapi.json"
MCP_MANIFEST_PATH = ROOT / "contracts" / "mcp-tools.json"

SEMVER_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
DATE_TAG_RE = re.compile(r"^v(\d{4}\.\d{2}\.\d{2})\.(\d+)$")


def _run(
    cmd: list[str],
    *,
    cwd: Path = ROOT,
    capture: bool = False,
    stdout_to_stderr: bool = False,
) -> subprocess.CompletedProcess[str]:
    if capture:
        return subprocess.run(
            cmd,
            cwd=cwd,
            text=True,
            check=True,
            capture_output=True,
        )
    return subprocess.run(
        cmd,
        cwd=cwd,
        text=True,
        check=True,
        stdout=sys.stderr if stdout_to_stderr else None,
    )


def list_git_tags() -> list[str]:
    result = _run(["git", "tag", "--list"], capture=True)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def current_head_tags() -> list[str]:
    result = _run(["git", "tag", "--points-at", "HEAD"], capture=True)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def compute_next_tag(
    existing_tags: list[str],
    *,
    bump: str,
    today: str | None = None,
) -> str:
    if bump == "date":
        date_str = today or datetime.now(UTC).strftime("%Y.%m.%d")
        seq_numbers = [
            int(match.group(2))
            for tag in existing_tags
            if (match := DATE_TAG_RE.fullmatch(tag)) is not None
            and match.group(1) == date_str
        ]
        next_seq = max(seq_numbers, default=0) + 1
        return f"v{date_str}.{next_seq}"

    parsed: list[tuple[int, int, int]] = []
    for tag in existing_tags:
        match = SEMVER_TAG_RE.fullmatch(tag)
        if match:
            parsed.append(
                (int(match.group(1)), int(match.group(2)), int(match.group(3)))
            )
    major, minor, patch = max(parsed, default=(0, 1, 0))
    if bump == "major":
        return f"v{major + 1}.0.0"
    if bump == "minor":
        return f"v{major}.{minor + 1}.0"
    if bump == "patch":
        return f"v{major}.{minor}.{patch + 1}"
    raise ValueError(f"Unsupported bump strategy: {bump}")


def load_protocol_metadata() -> dict[str, str]:
    openapi = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    mcp = json.loads(MCP_MANIFEST_PATH.read_text(encoding="utf-8"))
    return {
        "api_version": str(openapi["info"]["x-api-version"]),
        "openapi_sha256": str(mcp["openapi_sha256"]),
    }


def run_release_gates(*, full: bool, quiet_stdout: bool = False) -> list[str]:
    gates: list[tuple[str, list[str], Path]] = [
        (
            "protocol-drift",
            [
                "uv",
                "run",
                "--project",
                "backend",
                "python",
                "scripts/export_protocol.py",
                "--check",
            ],
            ROOT,
        ),
        (
            "release-invariants",
            [
                "uv",
                "run",
                "--frozen",
                "--group",
                "worker",
                "pytest",
                "tests/test_release_invariants.py",
                "tests/core/test_api_versioning.py",
                "tests/mcp/test_mcp_server.py",
            ],
            ROOT / "backend",
        ),
    ]
    if full:
        gates.extend(
            [
                (
                    "backend-ruff",
                    [
                        "uv",
                        "run",
                        "--frozen",
                        "--group",
                        "worker",
                        "ruff",
                        "check",
                        "app",
                        "tests",
                        "benchmarks",
                    ],
                    ROOT / "backend",
                ),
                (
                    "backend-pytest",
                    [
                        "uv",
                        "run",
                        "--frozen",
                        "--group",
                        "worker",
                        "pytest",
                        "-n",
                        "auto",
                        "-m",
                        "not postgres and not benchmark",
                    ],
                    ROOT / "backend",
                ),
                (
                    "backend-benchmarks",
                    [
                        "uv",
                        "run",
                        "--frozen",
                        "--group",
                        "worker",
                        "pytest",
                        "-m",
                        "benchmark",
                    ],
                    ROOT / "backend",
                ),
                (
                    "frontend-fast-checks",
                    ["corepack", "pnpm", "lint:fast"],
                    ROOT / "frontend",
                ),
                (
                    "frontend-typecheck",
                    ["corepack", "pnpm", "typecheck"],
                    ROOT / "frontend",
                ),
                (
                    "frontend-tests",
                    ["corepack", "pnpm", "test"],
                    ROOT / "frontend",
                ),
            ]
        )

    executed: list[str] = []
    for name, cmd, cwd in gates:
        _run(cmd, cwd=cwd, stdout_to_stderr=quiet_stdout)
        executed.append(name)
    return executed


def ensure_clean_worktree() -> None:
    status = _run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        capture=True,
    )
    if status.stdout.strip():
        raise RuntimeError(
            "Tracked files have uncommitted changes. "
            "Commit or stash before tagging a release."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run self-enforcing release gates and create an annotated "
            "release Git tag."
        ),
    )
    parser.add_argument(
        "--bump",
        choices=("date", "patch", "minor", "major"),
        default="date",
        help="Tag version strategy (default: date -> vYYYY.MM.DD.N).",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Explicit release tag name (must start with 'v').",
    )
    parser.add_argument(
        "--fast-gates-only",
        action="store_true",
        help=(
            "Run only protocol drift + invariant gates "
            "(used when full CI already passed on the same SHA)."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run gates and print planned tag without creating or pushing a Git tag.",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push the newly created tag to origin.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow running with uncommitted tracked changes (intended for --dry-run).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    if not args.allow_dirty:
        ensure_clean_worktree()

    existing_head = [t for t in current_head_tags() if t.startswith("v")]
    if existing_head and not args.dry_run and args.tag is None:
        payload: dict[str, Any] = {
            "status": "already_tagged",
            "tag": existing_head[0],
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"HEAD already tagged as {existing_head[0]}; skipping.")
        return 0

    executed_gates = run_release_gates(
        full=not args.fast_gates_only,
        quiet_stdout=args.json,
    )
    protocol = load_protocol_metadata()

    if args.tag:
        if not args.tag.startswith("v"):
            raise ValueError("Explicit --tag must start with 'v'")
        next_tag = args.tag
    else:
        next_tag = compute_next_tag(list_git_tags(), bump=args.bump)

    head_sha = _run(["git", "rev-parse", "HEAD"], capture=True).stdout.strip()
    annotation = (
        f"EquityLens release {next_tag}\n\n"
        f"Commit: {head_sha}\n"
        f"API-Version: {protocol['api_version']}\n"
        f"OpenAPI-SHA256: {protocol['openapi_sha256']}\n"
        f"Gates: {', '.join(executed_gates)}\n"
    )

    if not args.dry_run:
        _run(
            ["git", "tag", "-a", next_tag, "-m", annotation],
            stdout_to_stderr=args.json,
        )
        if args.push:
            _run(
                ["git", "push", "origin", next_tag],
                stdout_to_stderr=args.json,
            )

    payload = {
        "status": "dry_run" if args.dry_run else "tagged",
        "tag": next_tag,
        "commit": head_sha,
        "api_version": protocol["api_version"],
        "openapi_sha256": protocol["openapi_sha256"],
        "gates": executed_gates,
        "pushed": bool(args.push and not args.dry_run),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        verb = "Would tag" if args.dry_run else "Tagged"
        print(
            f"{verb} {next_tag} at {head_sha[:12]} "
            f"(api={protocol['api_version']}, gates={len(executed_gates)})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
