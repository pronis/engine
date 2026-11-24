"""Executable Gmail read tools: search, one thread, unread. GET endpoints only."""

from __future__ import annotations

from typing import Any, Callable

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _GmailAccountTool(BaseTool):
    """A Gmail tool: offered only while the Gmail account is connected."""

    group = "Google/Gmail"

    def available(self) -> bool:
        # Reads the token file, never the network; a missing or corrupt file
        # means not connected.
        from openjarvis.connectors.gmail import GmailConnector

        try:
            return GmailConnector().is_connected()
        except (OSError, ValueError):
            return False


class _GmailReadTool(_GmailAccountTool):
    """Shared shell: spec from the connector, refusals and HTTP errors as results."""

    # Mail is other people's text: non-local makes the executor stamp it as
    # external content (approval before a gated sink) and fence an injection.
    is_local = False

    def _call(self, run: Callable[[Any], str]) -> ToolResult:
        # Lazy import: connectors import the tools package (cycle otherwise).
        from openjarvis.connectors.gmail import GmailConnector, GmailReadRefused

        try:
            text = run(GmailConnector())
        except GmailReadRefused as exc:
            return ToolResult(tool_name=self.tool_id, content=str(exc), success=False)
        except (httpx.HTTPError, RuntimeError) as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Gmail read failed: {exc}",
                success=False,
            )
        return ToolResult(tool_name=self.tool_id, content=text, success=True)

    @property
    def spec(self) -> ToolSpec:
        from openjarvis.connectors.gmail import GmailConnector

        return next(t for t in GmailConnector().mcp_tools() if t.name == self.tool_id)


@ToolRegistry.register("gmail_search_emails")
class GmailSearchTool(_GmailReadTool):
    """Search mail with Gmail's own query syntax (see GmailConnector.search)."""

    tool_id = "gmail_search_emails"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.search(
                query=params.get("query") or "",
                max_results=params.get("max_results", 20),
            )
        )


@ToolRegistry.register("gmail_get_thread")
class GmailGetThreadTool(_GmailReadTool):
    """Read one conversation (see GmailConnector.get_thread)."""

    tool_id = "gmail_get_thread"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.get_thread(thread_id=params.get("thread_id") or "")
        )


@ToolRegistry.register("gmail_list_unread")
class GmailListUnreadTool(_GmailReadTool):
    """List unread mail, by default in the inbox (see GmailConnector.list_unread)."""

    tool_id = "gmail_list_unread"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.list_unread(
                label=str(params.get("label", "INBOX")),
                max_results=params.get("max_results", 20),
            )
        )
