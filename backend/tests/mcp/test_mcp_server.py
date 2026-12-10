import json

import httpx
import pytest

from app.app import app
from app.core.api_versioning import API_VERSION_HEADER, LATEST_API_VERSION
from app.mcp.protocol import build_mcp_manifest, validate_tool_arguments
from app.mcp.server import EquityLensMcpServer, serve_stdio


@pytest.mark.asyncio
async def test_mcp_server_initializes_lists_and_calls_health() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        server = EquityLensMcpServer.from_openapi(
            app.openapi(),
            http_client=client,
        )

        init = await server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        )
        assert init is not None
        assert init["result"]["serverInfo"]["apiVersion"] == LATEST_API_VERSION

        listed = await server.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )
        assert listed is not None
        tool_names = [tool["name"] for tool in listed["result"]["tools"]]
        assert "equitylens_health" in tool_names
        assert "equitylens_search_companies" in tool_names
        assert "equitylens_get_supply_chain_graph" in tool_names

        called = await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "equitylens_health", "arguments": {}},
            }
        )
        assert called is not None
        result = called["result"]
        assert result["isError"] is False
        assert result["structuredContent"]["status"] == 200
        assert result["structuredContent"]["api_version"] == LATEST_API_VERSION
        assert result["structuredContent"]["data"]["status"] == "ready"


@pytest.mark.asyncio
async def test_mcp_server_rejects_invalid_and_unknown_arguments_fail_closed() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        server = EquityLensMcpServer.from_openapi(
            app.openapi(),
            http_client=client,
        )

        missing = await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "equitylens_search_companies",
                    "arguments": {},
                },
            }
        )
        assert missing is not None
        assert missing["error"]["code"] == -32602
        assert "Missing required argument: q" in missing["error"]["message"]

        extra = await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "equitylens_health",
                    "arguments": {"unexpected": True},
                },
            }
        )
        assert extra is not None
        assert extra["error"]["code"] == -32602
        assert "Unknown argument" in extra["error"]["message"]

        bad_locale = await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {
                    "name": "equitylens_get_intelligence",
                    "arguments": {"symbol": "AAPL", "locale": "fr"},
                },
            }
        )
        assert bad_locale is not None
        assert bad_locale["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_mcp_server_detects_upstream_api_version_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers[API_VERSION_HEADER] == LATEST_API_VERSION
        return httpx.Response(
            200,
            json={"status": "ready"},
            headers={API_VERSION_HEADER: "2026-07-13"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://testserver",
    ) as client:
        server = EquityLensMcpServer.from_openapi(
            app.openapi(),
            http_client=client,
        )
        response = await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/call",
                "params": {"name": "equitylens_health", "arguments": {}},
            }
        )
        assert response is not None
        assert response["result"]["isError"] is True
        assert (
            response["result"]["structuredContent"]["code"]
            == "API_VERSION_MISMATCH"
        )


@pytest.mark.asyncio
async def test_mcp_stdio_loop_handles_ping_notifications_and_parse_errors() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        server = EquityLensMcpServer.from_openapi(
            app.openapi(),
            http_client=client,
        )
        lines = iter(
            [
                "{not-json}\n",
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
                + "\n",
                json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}) + "\n",
                "",
            ]
        )
        outputs: list[str] = []

        async def fake_read() -> str:
            return next(lines)

        await serve_stdio(server, read_line=fake_read, write_line=outputs.append)

        assert len(outputs) == 2
        assert json.loads(outputs[0])["error"]["code"] == -32700
        assert json.loads(outputs[1]) == {"jsonrpc": "2.0", "id": 99, "result": {}}


def test_validate_tool_arguments_enforces_max_length_from_openapi() -> None:
    manifest = build_mcp_manifest(app.openapi())
    search_tool = next(
        tool
        for tool in manifest["tools"]
        if tool["name"] == "equitylens_search_companies"
    )
    assert validate_tool_arguments(search_tool, {"q": "  AAPL  "}) == {"q": "AAPL"}
    with pytest.raises(ValueError, match="maxLength"):
        validate_tool_arguments(search_tool, {"q": "A" * 65})
