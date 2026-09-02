"""``jarvis mcp`` — expose OpenJarvis tools as an MCP server."""

from __future__ import annotations

import click


@click.group()
def mcp() -> None:
    """Expose OpenJarvis tools to external MCP clients."""


@mcp.command("serve")
def serve_cmd() -> None:
    """Serve the built-in tool set as an MCP server over stdio.

    Speaks JSON-RPC 2.0, one message per line, on stdin/stdout — the MCP
    stdio transport any MCP-aware client (this codebase's own
    ``StdioTransport`` included) can connect to.
    """
    from openjarvis.mcp.server import MCPServer

    MCPServer().serve_stdio()


__all__ = ["mcp"]
