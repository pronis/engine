"""imap_draft: appends a draft to the \\Drafts folder, never sends. Fake IMAP socket."""

from __future__ import annotations

import imaplib
import smtplib
import socketserver
import threading
from email import policy
from email.parser import BytesParser

import pytest

from openjarvis.connectors import imap as imap_mod
from openjarvis.connectors.oauth import save_tokens
from openjarvis.tools import imap_draft
from openjarvis.tools.imap_draft import ImapDraftTool

ME = "me@example.com"
LISTING = [
    b'* LIST (\\HasNoChildren) "/" "INBOX"',
    b'* LIST (\\HasNoChildren) "/" Drafts',  # decoy: name only, no attribute
    b'* LIST (\\HasNoChildren \\Drafts) "/" "Entw&APw-rfe"',
]


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server
        self.wfile.write(b"* OK fake IMAP ready\r\n")
        while line := self.rfile.readline():
            tag, _, rest = line.decode().rstrip("\r\n").partition(" ")
            verb = rest.split(" ", 1)[0].upper()
            srv.commands.append(verb)
            if verb == "CAPABILITY":
                self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
            elif verb == "LIST":
                self.wfile.write(b"\r\n".join(srv.listing) + b"\r\n")
            elif verb == "APPEND":
                size = int(rest.rsplit("{", 1)[1].rstrip("}"))
                self.wfile.write(b"+ go\r\n")
                raw = self.rfile.read(size)
                self.rfile.readline()  # trailing CRLF
                srv.appended.append((rest, raw))
            elif verb == "LOGOUT":
                self.wfile.write(b"* BYE\r\n")
            self.wfile.write(f"{tag} OK {verb} done\r\n".encode())
            if verb == "LOGOUT":
                return


class FakeImap(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, listing=LISTING):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.listing, self.commands, self.appended = listing, [], []


@pytest.fixture()
def server():
    srv = FakeImap()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def wired(server, tmp_path, monkeypatch):
    """One connected mailbox whose client dials the fake server."""
    creds = tmp_path / "imap.json"
    save_tokens(
        str(creds),
        {
            "email": ME,
            "password": "pw",
            "imap_host": "imap.example.com",
            "validated": True,
        },
    )
    monkeypatch.setattr(imap_mod, "_DEFAULT_CREDENTIALS_PATH", str(creds))
    # The class on the module now, as the tool looks it up: the connectors router
    # reloads connector modules, and a class imported at the top would then be a
    # stale copy the tool never uses.
    monkeypatch.setattr(
        imap_mod.IMAPConnector,
        "_make_imap_client",
        lambda self, host, port, security: imaplib.IMAP4(
            "127.0.0.1", server.server_address[1]
        ),
    )

    def no_smtp(*a, **k):
        raise AssertionError("SMTP touched")

    monkeypatch.setattr(smtplib.SMTP, "__init__", no_smtp)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", no_smtp)
    return server


def test_draft_lands_in_the_drafts_attribute_folder_with_pdf(wired, tmp_path):
    pdf = tmp_path / "Report 1.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    res = ImapDraftTool().execute(
        to=["bob@example.org"],
        subject="Hello",
        body="See attached.",
        attachments=[str(pdf)],
    )
    assert res.success, res.content
    assert len(wired.appended) == 1
    cmd, raw = wired.appended[0]
    assert '"Entw&APw-rfe"' in cmd and "(\\Draft)" in cmd
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    assert msg["From"] == ME and msg["To"] == "bob@example.org"
    assert msg["Subject"] == "Hello"
    assert msg.get_body(("plain",)).get_content().strip() == "See attached."
    [att] = list(msg.iter_attachments())
    assert att.get_filename() == "Report 1.pdf"
    assert att.get_content_type() == "application/pdf"
    assert att.get_content() == b"%PDF-1.4 fake"


def test_never_sends_only_login_list_append_logout(wired):
    assert ImapDraftTool().execute(to="a@example.org", body="x").success
    assert wired.commands
    assert set(wired.commands) <= {"CAPABILITY", "LOGIN", "LIST", "APPEND", "LOGOUT"}


def test_falls_back_to_folder_named_drafts_without_attribute(wired):
    wired.listing = [b'* LIST () "/" "INBOX"', b'* LIST () "/" "Drafts"']
    assert ImapDraftTool().execute(to="a@example.org", body="x").success
    assert '"Drafts"' in wired.appended[0][0]


def test_no_drafts_folder_fails(wired):
    wired.listing = [b'* LIST () "/" "INBOX"']
    res = ImapDraftTool().execute(to="a@example.org", body="x")
    assert not res.success and wired.appended == []


@pytest.mark.parametrize("kind", ["missing", "directory"])
def test_bad_attachment_refused_before_any_connection(wired, tmp_path, kind):
    path = tmp_path / "nope.pdf" if kind == "missing" else tmp_path
    res = ImapDraftTool().execute(to="a@example.org", body="x", attachments=[str(path)])
    assert not res.success and "regular file" in res.content
    assert wired.commands == [] and wired.appended == []


def test_total_size_cap(wired, tmp_path, monkeypatch):
    monkeypatch.setattr(imap_draft, "MAX_ATTACHMENT_BYTES", 10)
    big = tmp_path / "big.bin"
    big.write_bytes(b"0" * 11)
    res = ImapDraftTool().execute(to="a@example.org", body="x", attachments=[str(big)])
    assert not res.success and "over" in res.content
    assert wired.appended == []


def test_several_mailboxes_need_account(wired, tmp_path, monkeypatch):
    creds = imap_mod._DEFAULT_CREDENTIALS_PATH
    other = {
        "email": "second@example.net",
        "password": "pw2",
        "imap_host": "imap.example.net",
        "validated": True,
    }
    save_tokens(
        creds,
        {
            "email": ME,
            "password": "pw",
            "imap_host": "imap.example.com",
            "validated": True,
            "others": [other],
        },
    )
    res = ImapDraftTool().execute(to="a@example.org", body="x")
    assert not res.success and "second@example.net" in res.content
    ok = ImapDraftTool().execute(
        to="a@example.org", body="x", account="SECOND@example.net"
    )
    assert ok.success
    assert (
        BytesParser(policy=policy.default).parsebytes(wired.appended[0][1])["From"]
        == "second@example.net"
    )


def test_result_and_errors_hold_no_password(wired):
    res = ImapDraftTool().execute(to="a@example.org", body="x")
    assert "pw" not in res.content.replace("Drafts", "")
    bad = ImapDraftTool().execute(to="not-an-address", body="x")
    assert not bad.success


def test_every_draft_asks_the_owner():
    """No dial bar and no remembered "always allow" writes a draft unasked."""
    from openjarvis.security.approval_policy import ALWAYS_ASK

    assert ImapDraftTool().spec.requires_confirmation is True
    assert "imap_draft" in ALWAYS_ASK


def test_not_offered_when_no_mailbox_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(imap_mod, "_DEFAULT_CREDENTIALS_PATH", str(tmp_path / "x"))
    assert ImapDraftTool().available() is False


def test_every_attachment_is_a_risky_target(monkeypatch, tmp_path):
    """A file the agent names leaves the box: the approval prompt lists it even
    when every recipient is known."""
    from openjarvis.tools._stubs import SinkContext
    from openjarvis.tools.gmail_draft import GmailDraftTool

    monkeypatch.setattr(GmailDraftTool, "sink_target", lambda self, p, c: None)
    tool = ImapDraftTool()
    ctx = SinkContext("draft to a@example.com")
    assert tool.sink_target({"to": ["a@example.com"], "body": "x"}, ctx) is None
    target = tool.sink_target(
        {"to": ["a@example.com"], "body": "x", "attachments": ["/x/secret.pdf"]}, ctx
    )
    assert target == "attaches /x/secret.pdf"
