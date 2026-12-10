from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from app.core.api_versioning import API_VERSION_HEADER, LATEST_API_VERSION
from app.mcp.protocol import (
    build_http_request_parts,
    build_mcp_manifest,
    validate_tool_arguments,
)

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "equitylens-mcp"
SERVER_VERSION = LATEST_API_VERSION


def load_manifest_from_file(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class EquityLensMcpServer:
    """Lightweight JSON-RPC 2.0 MCP server backed by the single OpenAPI protocol."""

    def __init__(
        self,
        *,
        manifest: dict[str, Any],
        http_client: httpx.AsyncClient,
        api_version: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._manifest = manifest
        self._http_client = http_client
        self._api_version = api_version or str(
            manifest.get("api_version") or LATEST_API_VERSION
        )
        self._extra_headers = dict(extra_headers or {})
        self._tools_by_name: dict[str, dict[str, Any]] = {
            tool["name"]: tool for tool in manifest["tools"]
        }

    @classmethod
    def from_openapi(
        cls,
        openapi_schema: dict[str, Any],
        *,
        http_client: httpx.AsyncClient,
        api_version: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> EquityLensMcpServer:
        return cls(
            manifest=build_mcp_manifest(openapi_schema),
            http_client=http_client,
            api_version=api_version,
            extra_headers=extra_headers,
        )

    def public_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "inputSchema": tool["inputSchema"],
                "annotations": tool["annotations"],
            }
            for tool in self._manifest["tools"]
        ]

    async def handle_message(
        self,
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error_response(None, -32600, "Invalid JSON-RPC 2.0 request")

        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if not isinstance(method, str):
            return _error_response(req_id, -32600, "Missing method")

        # Notifications have no id and expect no response.
        if method.startswith("notifications/"):
            return None

        if method == "initialize":
            return _ok_response(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                        "apiVersion": self._api_version,
                    },
                },
            )

        if method == "ping":
            return _ok_response(req_id, {})

        if method == "tools/list":
            return _ok_response(req_id, {"tools": self.public_tools()})

        if method == "tools/call":
            return await self._handle_tool_call(req_id, params)

        return _error_response(req_id, -32601, f"Unknown method: {method}")

    async def _handle_tool_call(
        self,
        req_id: Any,
        params: Any,
    ) -> dict[str, Any]:
        if not isinstance(params, dict):
            return _error_response(req_id, -32602, "params must be an object")

        tool_name = params.get("name")
        if not isinstance(tool_name, str) or tool_name not in self._tools_by_name:
            return _error_response(
                req_id,
                -32602,
                f"Unknown tool: {tool_name!r}",
            )

        tool_def = self._tools_by_name[tool_name]
        try:
            validated_args = validate_tool_arguments(
                tool_def,
                params.get("arguments"),
            )
        except ValueError as error:
            return _error_response(req_id, -32602, str(error))

        method, path, query = build_http_request_parts(tool_def, validated_args)
        headers = {
            **self._extra_headers,
            API_VERSION_HEADER: self._api_version,
            "accept": "application/json",
        }
        try:
            response = await self._http_client.request(
                method,
                path,
                params=query or None,
                headers=headers,
            )
        except httpx.HTTPError as error:
            return _tool_result(
                req_id,
                payload={"code": "UPSTREAM_UNAVAILABLE", "detail": str(error)},
                is_error=True,
            )

        echoed_version = response.headers.get(API_VERSION_HEADER)
        if echoed_version and echoed_version != self._api_version:
            return _tool_result(
                req_id,
                payload={
                    "code": "API_VERSION_MISMATCH",
                    "expected": self._api_version,
                    "actual": echoed_version,
                },
                is_error=True,
            )

        try:
            payload = response.json()
        except ValueError:
            payload = {"raw": response.text}

        return _tool_result(
            req_id,
            payload={
                "status": response.status_code,
                "api_version": echoed_version or self._api_version,
                "data": payload,
            },
            is_error=response.status_code >= 400,
        )


def _ok_response(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error_response(
    req_id: Any,
    code: int,
    message: str,
) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_result(
    req_id: Any,
    *,
    payload: dict[str, Any],
    is_error: bool,
) -> dict[str, Any]:
    return _ok_response(
        req_id,
        {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(payload, ensure_ascii=False),
                }
            ],
            "structuredContent": payload,
            "isError": is_error,
        },
    )


async def serve_stdio(
    server: EquityLensMcpServer,
    *,
    read_line: Callable[[], Awaitable[str]] | None = None,
    write_line: Callable[[str], None] | None = None,
) -> None:
    reader = read_line or (lambda: asyncio.to_thread(sys.stdin.readline))
    writer = write_line or _write_stdout_line

    while True:
        raw = await reader()
        if not raw:
            break
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            writer(
                json.dumps(
                    _error_response(None, -32700, f"Parse error: {error}"),
                    ensure_ascii=False,
                )
            )
            continue
        response = await server.handle_message(message)
        if response is not None:
            writer(json.dumps(response, ensure_ascii=False))


def _write_stdout_line(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
