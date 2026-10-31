"""Shared shell of the Drive, Calendar and Contacts tools.

The spec comes from the connector's ``mcp_tools()`` by name; a refusal (the
connector said no, in text for the model) and an HTTP failure come back as a
failed ``ToolResult``, never an exception.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any, Callable, ClassVar

import httpx

from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class GoogleTool(BaseTool):
    """One Google service's tool: set ``connector`` ("module:Class") and ``service``."""

    connector: ClassVar[str]
    service: ClassVar[str]

    def _connector(self) -> Any:
        # Lazy import: connectors import the tools package (cycle otherwise).
        module, name = self.connector.split(":")
        return getattr(import_module(module), name)()

    def available(self) -> bool:
        # Reads the token file, never the network; a missing or corrupt file
        # means not connected.
        try:
            return self._connector().is_connected()
        except (OSError, ValueError):
            return False

    @property
    def spec(self) -> ToolSpec:
        return next(t for t in self._connector().mcp_tools() if t.name == self.tool_id)

    def _call(self, run: Callable[[Any], str]) -> ToolResult:
        from openjarvis.connectors.google_auth import GoogleRefused

        try:
            text = run(self._connector())
        except GoogleRefused as exc:
            return ToolResult(tool_name=self.tool_id, content=str(exc), success=False)
        except (httpx.HTTPError, RuntimeError) as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"{self.service} request failed: {exc}",
                success=False,
            )
        return ToolResult(tool_name=self.tool_id, content=text, success=True)


class GoogleReadTool(GoogleTool):
    """A read tool: what it returns is other people's text."""

    # Non-local makes the executor stamp the content as external (approval
    # before a gated sink) and fence an injection, as for Gmail.
    is_local = False
