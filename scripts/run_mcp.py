#!/usr/bin/env python3
"""Fixed CLI entrypoint for the EquityLens single-protocol MCP stdio server."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
DEFAULT_MANIFEST = ROOT / "contracts" / "mcp-tools.json"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx  # noqa: E402

from app.mcp.server import (  # noqa: E402
    EquityLensMcpServer,
    load_manifest_from_file,
    serve_stdio,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the EquityLens MCP stdio server backed by "
            "contracts/mcp-tools.json."
        ),
    )
    parser.add_argument(
        "--api-base-url",
        default=os.environ.get("EQUITYLENS_API_BASE_URL", "http://127.0.0.1:8000"),
        help="Upstream EquityLens FastAPI origin (default: EQUITYLENS_API_BASE_URL or http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--api-version",
        default=os.environ.get("EQUITYLENS_API_VERSION"),
        help="Explicit Stripe-style EquityLens-Version header override (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Path to the OpenAPI-derived MCP manifest JSON.",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="Print the fixed MCP tools contract and exit.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output for --list-tools.",
    )
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> int:
    manifest = load_manifest_from_file(args.manifest)
    async with httpx.AsyncClient(
        base_url=args.api_base_url.rstrip("/"),
        timeout=30.0,
    ) as client:
        server = EquityLensMcpServer(
            manifest=manifest,
            http_client=client,
            api_version=args.api_version,
        )
        if args.list_tools:
            tools = server.public_tools()
            if args.json:
                print(
                    json.dumps(
                        {
                            "api_version": manifest["api_version"],
                            "openapi_sha256": manifest["openapi_sha256"],
                            "tools": tools,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            else:
                for tool in tools:
                    print(f"{tool['name']}: {tool['description']}")
            return 0
        await serve_stdio(server)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
