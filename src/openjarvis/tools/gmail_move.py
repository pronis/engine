"""Executable ``gmail_move`` tool: the one write the assistant has on mail."""

from __future__ import annotations

from typing import Any

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import ToolSpec
from openjarvis.tools.gmail_read import _GmailAccountTool


@ToolRegistry.register("gmail_move")
class GmailMoveTool(_GmailAccountTool):
    """Move a Gmail message or thread to another label (see GmailConnector.move)."""

    tool_id = "gmail_move"

    @property
    def spec(self) -> ToolSpec:
        # Lazy import: connectors import the tools package (cycle otherwise).
        from openjarvis.connectors.gmail import GmailConnector

        return next(t for t in GmailConnector().mcp_tools() if t.name == "gmail_move")

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.connectors.gmail import GmailConnector, GmailMoveRefused

        try:
            text = GmailConnector().move(
                label=str(params.get("label", "")),
                message_id=str(params.get("message_id") or ""),
                thread_id=str(params.get("thread_id") or ""),
                archive=bool(params.get("archive", False)),
            )
        except GmailMoveRefused as exc:
            return ToolResult(tool_name=self.tool_id, content=str(exc), success=False)
        except (httpx.HTTPError, RuntimeError) as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Gmail move failed: {exc}",
                success=False,
            )
        return ToolResult(tool_name=self.tool_id, content=text, success=True)
