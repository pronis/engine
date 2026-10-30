"""gmail_move: the only write the assistant has on mail. Fake Gmail HTTP layer."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from openjarvis.connectors import gmail as gmail_mod
from openjarvis.connectors.gmail import GmailConnector

# Looked up on the module at call time: another test reloads it.
MSG = "18f9a3c4d5e6f708"
LABELS = {
    "labels": [
        {"id": "INBOX", "name": "INBOX", "type": "system"},
        {"id": "TRASH", "name": "TRASH", "type": "system"},
        {"id": "SPAM", "name": "SPAM", "type": "system"},
        {"id": "SENT", "name": "SENT", "type": "system"},
        {"id": "Label_7", "name": "Donors", "type": "user"},
        {"id": "Label_9", "name": "Grants/2026", "type": "user"},
    ]
}


def _conn(tmp_path: Path, **extra) -> GmailConnector:
    p = tmp_path / "gmail.json"
    p.write_text(json.dumps({"token": "t", **extra}), encoding="utf-8")
    return GmailConnector(credentials_path=str(p))


@pytest.fixture()
def api():
    with (
        patch.object(gmail_mod, "_gmail_api_list_labels", return_value=LABELS),
        patch.object(gmail_mod, "_gmail_api_modify_message") as msg,
        patch.object(gmail_mod, "_gmail_api_modify_thread") as thr,
    ):
        yield msg, thr


def test_tool_set_is_exactly_the_allowed_one(tmp_path: Path) -> None:
    import openjarvis.tools  # noqa: F401  (registers tools)
    from openjarvis.core.registry import ToolRegistry

    names = {t.name for t in _conn(tmp_path).mcp_tools()}
    assert names == {
        "gmail_search_emails",
        "gmail_get_thread",
        "gmail_list_unread",
        "gmail_move",
        # Deliberate addition: drafts only, tests/tools/test_gmail_draft.py.
        "gmail_draft",
    }
    # API helpers: a new send/delete/trash call would show up here.
    helpers = {n for n in dir(gmail_mod) if n.startswith("_gmail_api_")}
    assert helpers == {
        "_gmail_api_list_messages",
        "_gmail_api_get_message",
        "_gmail_api_modify_message",
        "_gmail_api_modify_thread",
        "_gmail_api_list_labels",
        # Deliberate addition: drafts.create; there is still no send helper.
        "_gmail_api_create_draft",
        # Deliberate addition: threads.get, a GET; tests/tools/test_gmail_read.py.
        "_gmail_api_get_thread",
    }
    # Executable engine tools touching Gmail.
    import importlib

    importlib.reload(importlib.import_module("openjarvis.tools.gmail_move"))
    importlib.reload(importlib.import_module("openjarvis.tools.gmail_draft"))
    importlib.reload(importlib.import_module("openjarvis.tools.gmail_read"))
    gm = {k for k in ToolRegistry.keys() if "gmail" in k or "mail" in k}
    assert gm == {
        "gmail_move",
        "gmail_draft",
        # Deliberate addition: the three read-only tools, GET endpoints only.
        "gmail_search_emails",
        "gmail_get_thread",
        "gmail_list_unread",
    }


def test_good_move_adds_label_and_archives(tmp_path: Path, api) -> None:
    msg, _ = api
    out = _conn(tmp_path).move(message_id=MSG, label="Donors", archive=True)
    assert "Donors" in out
    msg.assert_called_once()
    assert msg.call_args.args[1] == MSG
    assert msg.call_args.kwargs == {
        "add_labels": ["Label_7"],
        "remove_labels": ["INBOX"],
    }


def test_thread_move_without_archive(tmp_path: Path, api) -> None:
    msg, thr = api
    _conn(tmp_path).move(thread_id=MSG, label="Grants/2026")
    msg.assert_not_called()
    assert thr.call_args.kwargs == {"add_labels": ["Label_9"], "remove_labels": []}


def test_move_back_to_inbox(tmp_path: Path, api) -> None:
    msg, _ = api
    _conn(tmp_path).move(message_id=MSG, label="inbox")
    assert msg.call_args.kwargs["add_labels"] == ["INBOX"]


@pytest.mark.parametrize("label", ["TRASH", "SPAM", "SENT", "DRAFT", "UNREAD", "Nope"])
def test_system_and_unknown_labels_refused(tmp_path: Path, api, label) -> None:
    msg, thr = api
    with pytest.raises(gmail_mod.GmailMoveRefused) as e:
        _conn(tmp_path).move(message_id=MSG, label=label)
    assert "Donors" in str(e.value) and "Grants/2026" in str(e.value)
    msg.assert_not_called()
    thr.assert_not_called()


@pytest.mark.parametrize(
    "bad", ["", "../x", "abc", "18f9a3c4d5e6f708/trash", "XYZ" * 5]
)
def test_bad_ids_refused(tmp_path: Path, api, bad) -> None:
    with pytest.raises(gmail_mod.GmailMoveRefused):
        _conn(tmp_path).move(message_id=bad, label="Donors")
    msg, _ = api
    msg.assert_not_called()


def test_exactly_one_id_and_no_inbox_round_trip(tmp_path: Path, api) -> None:
    c = _conn(tmp_path)
    with pytest.raises(gmail_mod.GmailMoveRefused):
        c.move(message_id=MSG, thread_id=MSG, label="Donors")
    with pytest.raises(gmail_mod.GmailMoveRefused):
        c.move(message_id=MSG, label="INBOX", archive=True)


def test_readonly_scope_on_file_says_reconnect(tmp_path: Path, api) -> None:
    c = _conn(tmp_path, scope="openid https://www.googleapis.com/auth/gmail.readonly")
    with pytest.raises(gmail_mod.GmailMoveRefused, match="Reconnect Gmail"):
        c.move(message_id=MSG, label="Donors")
    api[0].assert_not_called()


def test_google_403_says_reconnect(tmp_path: Path) -> None:
    resp = MagicMock(status_code=403)
    err = httpx.HTTPStatusError("403", request=MagicMock(), response=resp)
    with (
        patch.object(gmail_mod, "_gmail_api_list_labels", return_value=LABELS),
        patch.object(gmail_mod, "_gmail_api_modify_message", side_effect=err),
        pytest.raises(gmail_mod.GmailMoveRefused, match="Reconnect Gmail"),
    ):
        _conn(tmp_path).move(message_id=MSG, label="Donors")


def test_tool_returns_refusal_text_not_a_crash(tmp_path: Path, api) -> None:
    from openjarvis.tools.gmail_move import GmailMoveTool

    c = _conn(tmp_path)
    with patch("openjarvis.connectors.gmail.GmailConnector", return_value=c):
        r = GmailMoveTool().execute(message_id=MSG, label="TRASH")
        ok = GmailMoveTool().execute(message_id=MSG, label="Donors")
    assert not r.success and "Existing user labels" in r.content
    assert ok.success


def test_proactive_delete_is_refused() -> None:
    from openjarvis.tools.proactive_tools import _exec_email_delete

    ok, msg = _exec_email_delete({"message_id": MSG})
    assert not ok and "not allowed" in msg
