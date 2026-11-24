"""Executable Google Contacts tools: read only (see GContactsConnector)."""

from __future__ import annotations

from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._google import GoogleReadTool, GoogleTool


class _Contacts(GoogleTool):
    connector = "openjarvis.connectors.gcontacts:GContactsConnector"
    service = "Google Contacts"
    group = "Google/Contacts"


@ToolRegistry.register("contacts_find")
class ContactsFindTool(_Contacts, GoogleReadTool):
    """Find contacts by name, email, phone or organization (GContactsConnector.find)."""

    tool_id = "contacts_find"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.find(
                query=params.get("query") or "",
                max_results=params.get("max_results", 20),
            )
        )


@ToolRegistry.register("contacts_get_info")
class ContactsGetInfoTool(_Contacts, GoogleReadTool):
    """One contact by resource name or email (GContactsConnector.get_info)."""

    tool_id = "contacts_get_info"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.get_info(identifier=params.get("identifier") or "")
        )
