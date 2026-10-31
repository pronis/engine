"""Executable ``gmail_draft`` tool: writes a draft into Gmail's Drafts, never sends."""

from __future__ import annotations

import email.utils
import re
from typing import Any

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import SinkContext, ToolSpec
from openjarvis.tools.gmail_read import _GmailAccountTool


def _typed(address: str, text: str) -> bool:
    """Whether *address* stands as a whole address in *text* (the user's words)."""
    return bool(re.search(rf"(?<![\w.+-]){re.escape(address)}(?![\w-]|\.\w)", text))


@ToolRegistry.register("gmail_draft")
class GmailDraftTool(_GmailAccountTool):
    """Save a draft mail (see GmailConnector.draft); the person sends it."""

    tool_id = "gmail_draft"

    @property
    def spec(self) -> ToolSpec:
        # Lazy import: connectors import the tools package (cycle otherwise).
        from openjarvis.connectors.gmail import GmailConnector

        return next(t for t in GmailConnector().mcp_tools() if t.name == "gmail_draft")

    def sink_target(self, params: dict, context: SinkContext) -> str | None:
        """The addresses the user neither typed nor keeps as contacts.

        Contacts not connected raises, so every address the user did not type
        is unknown: the executor treats the failure as risky.
        """
        from openjarvis.connectors.gcontacts import GContactsConnector

        parts = []
        for field in ("to", "cc"):
            value = params.get(field) or ""
            parts += [value] if isinstance(value, str) else list(value)
        addrs = {
            a.strip().lower()
            for _, a in email.utils.getaddresses([str(p) for p in parts])
            if a.strip()
        }
        typed = context.user_text.lower()
        unknown = sorted(a for a in addrs if not _typed(a, typed))
        if not unknown:
            return None
        contacts = GContactsConnector()
        unknown = [a for a in unknown if not contacts.knows_address(a)]
        return (
            "draft to " + ", ".join(unknown) + " (not a contact)" if unknown else None
        )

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
