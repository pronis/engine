"""``GET /v1/mail/recent``: the connected IMAP accounts' newest messages, owner only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.connectors._stubs import Document  # noqa: E402
from openjarvis.core.registry import ConnectorRegistry  # noqa: E402
from openjarvis.server import mail_router  # noqa: E402

READER = "cockpit"


class FakeMailbox:
    """Two accounts: one answering with a message, one whose login was refused."""

    def __init__(self, max_messages=None, unseen_only=False):
        self.max_messages = max_messages
        self.reached = {}
        FakeMailbox.asked.append((max_messages, unseen_only))

    asked = []

    marked = []

    def is_connected(self):
        return True

    def mark_seen(self, address, uid, uidvalidity):
        if not uid.isdigit():
            raise ValueError("uid and uidvalidity must be numbers")
        FakeMailbox.marked.append((address, uid, uidvalidity))
        return uidvalidity == "777"

    def sync(self):
        yield Document(
            doc_id="imap:<1@x>",
            source="imap",
            doc_type="email",
            content="the letter itself",
            metadata={
                "account": "me@one.example",
                "imap_uid": "41",
                "imap_uidvalidity": "777",
                "headers": {"subject": "hi"},
                "seen": True,
                "flagged": True,
            },
        )
        self.reached = {"me@one.example": True, "me@two.example": False}


@pytest.fixture
def mailbox(monkeypatch):
    monkeypatch.setattr(mail_router, "MAIL_CONNECTORS", ("imap",))
    ConnectorRegistry.register_value("imap", FakeMailbox)


def _as(principal, readers=(READER,)) -> TestClient:
    app = FastAPI()
    app.include_router(mail_router.router)
    app.state.config = SimpleNamespace(
        security=SimpleNamespace(mail_read_principals=list(readers))
    )

    @app.middleware("http")
    async def _principal(request, call_next):
        if principal:
            request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


@pytest.mark.parametrize(
    "principal, readers",
    [(None, (READER,)), ("surface", (READER,)), (READER, ())],
)
def test_only_a_named_principal_reads_the_mail(mailbox, principal, readers):
    assert _as(principal, readers).get("/v1/mail/recent").status_code == 403


def test_each_account_answers_with_messages_and_whether_it_was_reached(mailbox):
    response = _as(READER).get("/v1/mail/recent?limit=5")
    assert response.status_code == 200
    accounts = response.json()["accounts"]
    assert accounts == [
        {
            "connector": "imap",
            "account": "me@one.example",
            "reached": True,
            "messages": [
                {
                    "id": "imap:<1@x>",
                    "headers": {"subject": "hi"},
                    "read": True,
                    "flagged": True,
                    "body": "the letter itself",
                    "uid": "41",
                    "uidvalidity": "777",
                }
            ],
        },
        {
            "connector": "imap",
            "account": "me@two.example",
            "reached": False,
            "messages": [],
        },
    ]


def test_a_long_body_is_cut(mailbox, monkeypatch):
    monkeypatch.setattr(mail_router, "BODY_CHARS", 3)
    accounts = _as(READER).get("/v1/mail/recent").json()["accounts"]
    assert accounts and accounts[0]["messages"][0]["body"] == "the"


def test_the_limit_is_bounded(mailbox):
    assert _as(READER).get("/v1/mail/recent?limit=500").status_code == 422
    assert _as(READER).get("/v1/mail/recent?limit=500&unseen=true").status_code == 200
    assert (
        _as(READER).get("/v1/mail/recent?limit=2001&unseen=true").status_code == 422
    )


def test_unseen_asks_each_connector_for_its_newest_unread(mailbox):
    FakeMailbox.asked.clear()
    _as(READER).get("/v1/mail/recent?limit=30&unseen=true")
    _as(READER).get("/v1/mail/recent?limit=5")
    assert FakeMailbox.asked == [(30, True), (5, False)]


SEEN = {
    "connector": "imap",
    "account": "me@one.example",
    "uid": "41",
    "uidvalidity": "777",
}


def test_opening_a_message_marks_it_seen_on_its_server(mailbox):
    FakeMailbox.marked.clear()
    response = _as(READER).post("/v1/mail/seen", json=SEEN)
    assert response.status_code == 200 and response.json() == {"seen": True}
    assert FakeMailbox.marked == [("me@one.example", "41", "777")]


@pytest.mark.parametrize(
    "change, status",
    [({"uidvalidity": "1"}, 409), ({"uid": "1:*"}, 422), ({"connector": "gmail"}, 404)],
)
def test_a_stale_or_widened_mark_is_refused(mailbox, change, status):
    response = _as(READER).post("/v1/mail/seen", json={**SEEN, **change})
    assert response.status_code == status


def test_only_a_named_principal_marks_mail_seen(mailbox):
    FakeMailbox.marked.clear()
    assert _as("surface").post("/v1/mail/seen", json=SEEN).status_code == 403
    assert FakeMailbox.marked == []
