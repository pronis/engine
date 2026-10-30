"""gmail_draft: writes a draft into Gmail's Drafts folder, never sends. Fake HTTP."""

from __future__ import annotations

import base64
import email
import json
from email import policy
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from openjarvis.connectors import gmail as gmail_mod
from openjarvis.connectors.gmail import GmailConnector

MSG = "18f9a3c4d5e6f708"
ORIGINAL = {
    "id": MSG,
    "threadId": "18f9a3c4d5e6aaaa",
    "payload": {
        "headers": [
            {"name": "Subject", "value": "Grant report"},
            {"name": "Message-ID", "value": "<orig@mail.example>"},
            {"name": "References", "value": "<first@mail.example>"},
        ]
    },
}


class FakeHttp:
    """Records every URL the Gmail layer touches; answers like Gmail."""

    def __init__(self, original=ORIGINAL, post_status=200):
        self.urls: list[str] = []
        self.posts: list[dict] = []
        self.original = original
        self.post_status = post_status

    def _resp(self, status, body):
        r = MagicMock(status_code=status)
        r.json.return_value = body
        if status >= 400:
            r.raise_for_status.side_effect = httpx.HTTPStatusError(
                str(status), request=MagicMock(), response=r
            )
        return r

    def get(self, url, **kw):
        self.urls.append(url)
        return self._resp(200, self.original)

    def post(self, url, **kw):
        self.urls.append(url)
        self.posts.append(kw["json"])
        return self._resp(self.post_status, {"id": "r-draft1", "message": {}})


@pytest.fixture()
def http():
    fake = FakeHttp()
    with (
        patch.object(gmail_mod.httpx, "get", fake.get),
        patch.object(gmail_mod.httpx, "post", fake.post),
    ):
        yield fake


def _conn(tmp_path: Path, **extra) -> GmailConnector:
    p = tmp_path / "gmail.json"
    p.write_text(json.dumps({"token": "t", **extra}), encoding="utf-8")
    return GmailConnector(credentials_path=str(p))


def _mime(fake: FakeHttp):
    raw = fake.posts[-1]["message"]["raw"]
    return email.message_from_bytes(
        base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=policy.default
    )


def test_new_draft_builds_the_mime(tmp_path: Path, http) -> None:
    out = _conn(tmp_path).draft(
        to=["a@ngo.example", "Bob <b@ngo.example>"],
        cc="c@ngo.example",
        subject="Hello",
        body="Line one\nLine two é",
    )
    assert http.urls == ["https://gmail.googleapis.com/gmail/v1/users/me/drafts"]
    assert "threadId" not in http.posts[0]["message"]
    m = _mime(http)
    assert m["To"] == "a@ngo.example, Bob <b@ngo.example>"
    assert m["Cc"] == "c@ngo.example"
    assert m["Subject"] == "Hello"
    assert m["In-Reply-To"] is None
    assert m.get_content().strip() == "Line one\nLine two é"
    assert "r-draft1" in out and "NOT sent" in out and "Drafts" in out


def test_reply_threads_and_prefixes_subject(tmp_path: Path, http) -> None:
    _conn(tmp_path).draft(
        to="a@ngo.example", subject="", body="Thanks", reply_to_message_id=MSG
    )
    assert http.urls[0].endswith(f"/messages/{MSG}")
    assert http.posts[0]["message"]["threadId"] == "18f9a3c4d5e6aaaa"
    m = _mime(http)
    assert m["Subject"] == "Re: Grant report"
    assert m["In-Reply-To"] == "<orig@mail.example>"
    assert m["References"] == "<first@mail.example> <orig@mail.example>"


def test_reply_does_not_double_re(tmp_path: Path) -> None:
    orig = json.loads(json.dumps(ORIGINAL))
    orig["payload"]["headers"][0]["value"] = "RE: Grant report"
    fake = FakeHttp(original=orig)
    with (
        patch.object(gmail_mod.httpx, "get", fake.get),
        patch.object(gmail_mod.httpx, "post", fake.post),
    ):
        _conn(tmp_path).draft(
            to="a@ngo.example", subject="", body="x", reply_to_message_id=MSG
        )
    assert _mime(fake)["Subject"] == "RE: Grant report"


def test_explicit_subject_wins_on_reply(tmp_path: Path, http) -> None:
    _conn(tmp_path).draft(
        to="a@ngo.example", subject="New topic", body="x", reply_to_message_id=MSG
    )
    assert _mime(http)["Subject"] == "New topic"


@pytest.mark.parametrize("field", ["to", "cc", "subject"])
def test_crlf_in_headers_refused_without_http(tmp_path: Path, http, field) -> None:
    args = {"to": "a@ngo.example", "subject": "Hi", "body": "x", "cc": ""}
    args[field] = args[field] + "x\r\nBcc: evil@evil.example"
    with pytest.raises(gmail_mod.GmailDraftRefused):
        _conn(tmp_path).draft(**args)
    assert http.urls == []


@pytest.mark.parametrize(
    "bad", ["", "nobody", "a@b.example, nope", "<>", ["ok@b.example", "bad"]]
)
def test_bad_address_refused(tmp_path: Path, http, bad) -> None:
    with pytest.raises(gmail_mod.GmailDraftRefused):
        _conn(tmp_path).draft(to=bad, subject="Hi", body="x")
    assert http.urls == []


def test_length_caps_and_empty_body(tmp_path: Path, http) -> None:
    c = _conn(tmp_path)
    for kw in (
        {"subject": "s" * 1000, "body": "x"},
        {"subject": "s", "body": "x" * 200_000},
        {"subject": "s", "body": "  "},
        {"subject": "", "body": "x"},
    ):
        with pytest.raises(gmail_mod.GmailDraftRefused):
            c.draft(to="a@ngo.example", **kw)
    assert http.urls == []


@pytest.mark.parametrize("bad", ["../x", "abc", "18f9a3c4d5e6f708/send", "XYZ" * 5])
def test_bad_reply_id_refused(tmp_path: Path, http, bad) -> None:
    with pytest.raises(gmail_mod.GmailDraftRefused, match="Gmail id"):
        _conn(tmp_path).draft(
            to="a@ngo.example", subject="s", body="x", reply_to_message_id=bad
        )
    assert http.urls == []


def test_google_403_says_reconnect(tmp_path: Path) -> None:
    fake = FakeHttp(post_status=403)
    with (
        patch.object(gmail_mod.httpx, "get", fake.get),
        patch.object(gmail_mod.httpx, "post", fake.post),
        pytest.raises(gmail_mod.GmailDraftRefused, match="Reconnect Gmail"),
    ):
        _conn(tmp_path).draft(to="a@ngo.example", subject="s", body="x")


def test_readonly_scope_on_file_says_reconnect(tmp_path: Path, http) -> None:
    c = _conn(tmp_path, scope="openid https://www.googleapis.com/auth/gmail.readonly")
    with pytest.raises(gmail_mod.GmailDraftRefused, match="Reconnect Gmail"):
        c.draft(to="a@ngo.example", subject="s", body="x")
    assert http.urls == []


def test_never_touches_a_send_endpoint(tmp_path: Path, http) -> None:
    c = _conn(tmp_path)
    c.draft(to="a@ngo.example", subject="s", body="x")
    c.draft(to="a@ngo.example", subject="", body="x", reply_to_message_id=MSG)
    assert len(http.urls) == 3
    assert not [u for u in http.urls if "send" in u.lower()]
    assert all(
        u.split("/users/me/")[1].split("/")[0] in {"drafts", "messages"}
        for u in http.urls
    )
    assert not hasattr(gmail_mod, "_gmail_api_send")


def test_tool_returns_text_not_a_crash(tmp_path: Path, http) -> None:
    from openjarvis.tools.gmail_draft import GmailDraftTool

    c = _conn(tmp_path)
    with patch("openjarvis.connectors.gmail.GmailConnector", return_value=c):
        bad = GmailDraftTool().execute(to="nobody", subject="s", body="x")
        ok = GmailDraftTool().execute(
            to="a@ngo.example", subject="s", body="x", cc="c@ngo.example"
        )
    assert not bad.success and "address" in bad.content.lower()
    assert ok.success and "NOT sent" in ok.content
    assert GmailDraftTool().spec.name == "gmail_draft"
    assert set(GmailDraftTool().spec.parameters["required"]) == {"to", "body"}
