"""``jarvis mcp serve`` — real subprocess handshake over the stdio transport."""

from __future__ import annotations

import sys

from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.transport import StdioTransport


def test_stdio_serve_handshake_and_list_tools():
    """An MCPClient over StdioTransport can talk to the CLI's stdio server."""
    transport = StdioTransport(
        [sys.executable, "-m", "openjarvis.cli", "mcp", "serve"],
        response_timeout=30.0,
    )
    client = MCPClient(transport)
    try:
        init_result = client.initialize()
        assert "tools" in init_result["capabilities"]
        assert init_result["serverInfo"]["name"] == "openjarvis"

        tools = client.list_tools()
        names = {t.name for t in tools}
        assert "calculator" in names

        result = client.call_tool("calculator", {"expression": "2+2"})
        assert result["isError"] is False
        assert "4" in result["content"][0]["text"]
    finally:
        client.close()
