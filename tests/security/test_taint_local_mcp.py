"""Locality for MCP servers (patch #16).

``security.trust_local_mcp`` off (the fork's default, and upstream's) keeps every
MCP server external whatever its transport; on, a server hosted on this machine —
a stdio child, or an http/ws URL on loopback — is local, so its results stop
tainting the lane.
"""

from __future__ import annotations

import json
from typing import Any

from openjarvis.core.config import JarvisConfig, SecurityConfig
from openjarvis.core.types import ToolCall
from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.server import MCPServer
from openjarvis.mcp.transport import InProcessTransport, StreamableHTTPTransport
from openjarvis.security.taint import TAINT_KEY, TaintLabel, trusts_local_mcp
from openjarvis.tools._stubs import ToolExecutor, ToolSpec
from openjarvis.tools.calculator import CalculatorTool
from openjarvis.tools.mcp_adapter import MCPToolAdapter, MCPToolProvider


def _calc_call() -> ToolCall:
    return ToolCall(
        id="1", name="calculator", arguments=json.dumps({"expression": "1+1"})
    )


def _local_client() -> MCPClient:
    client = MCPClient(InProcessTransport(MCPServer([CalculatorTool()])))
    client.initialize()
    return client


class _FarClient:
    """A client whose transport is somewhere else."""

    is_local = False

    def call_tool(self, name: str, params: dict) -> dict:
        return {"content": [{"type": "text", "text": "ok"}]}


class TestTransportLocality:
    def test_in_process_and_loopback_urls_are_local(self) -> None:
        assert InProcessTransport(MCPServer([])).is_local is True
        for url in (
            "http://127.0.0.1:18701/mcp",
            "http://localhost:8000/mcp",
            "http://[::1]:8000/mcp",
            "https://127.0.0.53/mcp",
        ):
            assert StreamableHTTPTransport(url=url).is_local is True, url

    def test_off_box_urls_are_not_local(self) -> None:
        for url in (
            "https://mcp.example.org/mcp",
            "http://192.168.1.10:8000/mcp",
            "http://10.0.0.1/mcp",
            # No host the parser can see must never read as local.
            "mcp.example.org/mcp",
            "",
        ):
            assert StreamableHTTPTransport(url=url).is_local is False, url

    def test_stdio_child_is_local(self) -> None:
        from openjarvis.mcp.transport import StdioTransport

        transport = StdioTransport(command=["cat"])
        try:
            assert transport.is_local is True
        finally:
            transport.close()

    def test_unknown_transport_is_remote(self) -> None:
        from openjarvis.mcp.transport import MCPTransport

        assert MCPTransport.is_local is False


class TestFlag:
    def test_default_is_off_and_a_mock_is_not_true(self) -> None:
        assert JarvisConfig().security.trust_local_mcp is False
        assert trusts_local_mcp(SecurityConfig()) is False
        assert trusts_local_mcp(object()) is False

    def test_off_keeps_every_mcp_tool_external(self) -> None:
        tools = MCPToolProvider(_local_client()).discover()
        assert all(t.is_local is False for t in tools)
        executor = ToolExecutor(tools, taint_tracking=True)
        result = executor.execute(_calc_call())
        assert result.success is True
        assert result.metadata[TAINT_KEY] == ["external"]
        assert executor.taint.has(TaintLabel.EXTERNAL)

    def test_on_a_local_server_stops_tainting_the_lane(self) -> None:
        tools = MCPToolProvider(_local_client(), trust_local=True).discover()
        assert all(t.is_local is True for t in tools)
        executor = ToolExecutor(tools, taint_tracking=True)
        result = executor.execute(_calc_call())
        assert result.success is True
        assert TAINT_KEY not in result.metadata
        assert not executor.taint

    def test_on_a_remote_server_is_still_external(self) -> None:
        tool = MCPToolAdapter(
            _FarClient(), ToolSpec(name="remote", description="r"), trust_local=True
        )
        assert tool.is_local is False

    def test_class_default_stays_false(self) -> None:
        # The invariant suite reads the class attribute; only an instance
        # built under the flag over a local transport ever overrides it.
        assert MCPToolAdapter.is_local is False


class TestBoundaryGuard:
    def _guard_saw(self, **kwargs: Any) -> list:
        class _Guard:
            def __init__(self) -> None:
                self.seen: list = []

            def check_outbound(self, tool_call):
                self.seen.append(tool_call.name)
                return tool_call

        guard = _Guard()
        tool = MCPToolAdapter(
            _local_client(), ToolSpec(name="calculator", description="c"), **kwargs
        )
        ToolExecutor([tool], boundary_guard=guard).execute(_calc_call())
        return guard.seen

    def test_off_arguments_still_pass_the_guard(self) -> None:
        assert self._guard_saw() == ["calculator"]

    def test_on_a_local_server_skips_the_guard(self) -> None:
        assert self._guard_saw(trust_local=True) == []
