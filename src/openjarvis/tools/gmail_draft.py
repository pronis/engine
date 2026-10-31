"""Executable ``gmail_draft`` tool: writes a draft into Gmail's Drafts, never sends."""

from __future__ import annotations

from typing import Any

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import ToolSpec
from openjarvis.tools.gmail_read import _GmailAccountTool


@ToolRegistry.register("gmail_draft")
class GmailDraftTool(_GmailAccountTool):
    """Save a draft mail (see GmailConnector.draft); the person sends it."""

    tool_id = "gmail_draft"

    @property
    def spec(self) -> ToolSpec:
        # Lazy import: connectors import the tools package (cycle otherwise).
        from openjarvis.connectors.gmail import GmailConnector

        return next(t for t in GmailConnector().mcp_tools() if t.name == "gmail_draft")

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.connectors.gmail import GmailConnector, GmailDraftRefused

        try:
            text = GmailConnector().draft(
                to=params.get("to") or "",
                cc=params.get("cc") or "",
                subject=str(params.get("subject") or ""),
                body=str(params.get("body") or ""),
                reply_to_message_id=str(params.get("reply_to_message_id") or ""),
            )
        except GmailDraftRefused as exc:
            return ToolResult(tool_name=self.tool_id, content=str(exc), success=False)
        except (httpx.HTTPError, RuntimeError) as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Gmail draft failed: {exc}",
                success=False,
            )
        return ToolResult(tool_name=self.tool_id, content=text, success=True)
