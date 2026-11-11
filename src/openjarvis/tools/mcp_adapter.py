"""MCP tool adapter — wraps external MCP server tools as native BaseTool instances."""

from __future__ import annotations

from typing import Any, List

from openjarvis.core.types import ToolResult
from openjarvis.mcp.client import MCPClient
from openjarvis.tools._stubs import BaseTool, ToolSpec


class MCPToolAdapter(BaseTool):
    """Wraps a single MCP-hosted tool as a native BaseTool.

    This adapter enables tools discovered from external MCP servers to
    be used seamlessly within OpenJarvis agents via the ``ToolExecutor``.

    Parameters
    ----------
    client:
        The ``MCPClient`` connected to the external MCP server.
    tool_spec:
        The ``ToolSpec`` describing this tool (from ``MCPClient.list_tools()``).
    trust_local:
        ``security.trust_local_mcp``. Off (the default) every MCP server is
        external, whatever its transport. On, a server this machine hosts —
        a stdio child process, or an http/ws URL on loopback — counts as
        local, so its arguments skip the BoundaryGuard and its results do not
        taint the lane.
    """

    tool_id = "mcp_adapter"
    # An MCP server is another process, often another machine: its arguments
    # cross the device boundary and its output is external content. Instances
    # override this to True only under ``security.trust_local_mcp``.
    is_local = False

    def __init__(
        self,
        client: MCPClient,
        tool_spec: ToolSpec,
        *,
        trust_local: bool = False,
    ) -> None:
        self._client = client
        self._spec = tool_spec
        if trust_local and getattr(client, "is_local", False) is True:
            self.is_local = True

    # The executor hands ``execute`` an ``on_progress`` for the server's progress notes.
    streams_progress = True

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    def execute(self, **params: Any) -> ToolResult:
        """Execute the remote MCP tool and return a ToolResult. ``on_progress``, when
        given, is not an argument of the tool: it gets each progress message the server
        streams (``MCPClient.call_tool``)."""
        on_progress = params.pop("on_progress", None)
        try:
            if on_progress is None:
                result = self._client.call_tool(self._spec.name, params)
            else:
                result = self._client.call_tool(
                    self._spec.name, params, on_progress=on_progress
                )
            content_parts = result.get("content", [])
            text = "\n".join(
                p.get("text", "") for p in content_parts if isinstance(p, dict)
            )
            return ToolResult(
                tool_name=self._spec.name,
                content=text,
                success=not result.get("isError", False),
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self._spec.name,
                content=f"MCP tool error: {exc}",
                success=False,
            )


class MCPToolProvider:
    """Discovers tools from an MCP server and returns BaseTool adapters.

    Parameters
    ----------
    client:
        The ``MCPClient`` connected to the MCP server.
    trust_local:
        ``security.trust_local_mcp``; see :class:`MCPToolAdapter`.
    """

    def __init__(self, client: MCPClient, *, trust_local: bool = False) -> None:
        self._client = client
        self._trust_local = trust_local

    def discover(self) -> List[BaseTool]:
        """Discover available tools and return them as BaseTool adapters."""
        specs = self._client.list_tools()
        return [
            MCPToolAdapter(self._client, s, trust_local=self._trust_local)
            for s in specs
        ]


__all__ = ["MCPToolAdapter", "MCPToolProvider"]
