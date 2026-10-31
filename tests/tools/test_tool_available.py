"""A tool whose account is not connected is not offered to the model."""

from __future__ import annotations

import inspect
import json

import pytest

from openjarvis.connectors import oauth
from openjarvis.tools import (
    calculator,
    gcalendar_tools,
    gcontacts_tools,
    gdrive_tools,
    gmail_draft,
    gmail_move,
    gmail_read,
    think,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, build_tool_descriptions

MODULES = [
    gmail_read,
    gmail_move,
    gmail_draft,
    gdrive_tools,
    gcalendar_tools,
    gcontacts_tools,
    calculator,
    think,
]
ACCOUNT_PREFIXES = ("gmail_", "gdrive_", "calendar_", "contacts_")


def _staff_tools() -> list[BaseTool]:
    found = {}
    for module in MODULES:
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(cls, BaseTool)
                and cls.__module__ == module.__name__
                and isinstance(getattr(cls, "tool_id", None), str)
            ):
                found[cls.tool_id] = cls()
    return list(found.values())


@pytest.fixture()
def token(tmp_path, monkeypatch):
    path = tmp_path / "google.json"
    monkeypatch.setattr(oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(path))
    # A connector's own file wins over the shared one: keep the real home out.
    for module in ("gmail", "gdrive", "gcalendar", "gcontacts"):
        monkeypatch.setattr(
            f"openjarvis.connectors.{module}._DEFAULT_CREDENTIALS_PATH",
            str(tmp_path / f"{module}.json"),
        )

    def write(*scopes: str) -> None:
        path.write_text(
            json.dumps({"access_token": "t", "scope": "openid " + " ".join(scopes)})
        )

    return write


def _offered(executor: ToolExecutor) -> list[str]:
    return [t["function"]["name"] for t in executor.get_openai_tools()]


def test_gmail_only_token_offers_gmail_and_no_other_google_tool(token):
    token(oauth.GOOGLE_GMAIL_SCOPE)
    executor = ToolExecutor(_staff_tools())
    assert len(executor.available_tools()) > 0
    offered = _offered(executor)
    assert {"gmail_search_emails", "gmail_move", "gmail_draft"} <= set(offered)
    other = ("gdrive_", "calendar_", "contacts_")
    assert not [n for n in offered if n.startswith(other)]
    assert [s.name for s in executor.available_tools()] == offered


def test_the_same_executor_offers_drive_once_the_scope_is_granted(token):
    token(oauth.GOOGLE_GMAIL_SCOPE)
    executor = ToolExecutor(_staff_tools())
    assert not [n for n in _offered(executor) if n.startswith("gdrive_")]
    token(oauth.GOOGLE_GMAIL_SCOPE, oauth.GOOGLE_DRIVE_SCOPE)
    offered = _offered(executor)
    assert {
        "gdrive_search_files",
        "gdrive_save",
        "gdrive_bin",
        "gdocs_append",
        "gdocs_replace",
    } <= set(offered)
    assert not [n for n in offered if n.startswith(("calendar_", "contacts_"))]


def test_no_token_offers_only_tools_without_an_account(token):
    executor = ToolExecutor(_staff_tools())
    offered = _offered(executor)
    assert offered
    assert not [n for n in offered if n.startswith(ACCOUNT_PREFIXES)]


def test_a_corrupt_token_means_not_connected(token, tmp_path):
    (tmp_path / "google.json").write_text("{not json")
    tools = [t for t in _staff_tools() if t.tool_id.startswith(ACCOUNT_PREFIXES)]
    assert tools
    assert not any(t.available() for t in tools)


def test_text_descriptions_leave_out_unavailable_tools(token):
    token(oauth.GOOGLE_GMAIL_SCOPE)
    text = build_tool_descriptions(_staff_tools())
    assert "### gmail_search_emails" in text
    assert "### gdrive_search_files" not in text
    assert "### calendar_get_events_today" not in text
    assert "### contacts_find" not in text


def test_tools_without_an_account_are_always_offered(token):
    executor = ToolExecutor(_staff_tools())
    assert {"think", "calculator"} <= set(_offered(executor))
    assert "### think" in build_tool_descriptions(_staff_tools())
