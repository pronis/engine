"""Executable ``imap_draft`` tool: writes a draft (with attachments) into an IMAP
mailbox's Drafts folder, never sends. The IMAP twin of ``gmail_draft``."""

from __future__ import annotations

import imaplib
import mimetypes
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import ToolSpec
from openjarvis.tools.gmail_draft import GmailDraftTool

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


class ImapDraftRefused(ValueError):
    """A draft the assistant may not write; the text is shown to the model."""


def _attachments(paths: Any) -> list[tuple[Path, bytes]]:
    parts = [paths] if isinstance(paths, str) else list(paths or [])
    found: list[tuple[Path, bytes]] = []
    total = 0
    for raw in parts:
        if not isinstance(raw, str) or not raw.strip():
            raise ImapDraftRefused("'attachments' must be a list of file paths.")
        path = Path(raw).expanduser()
        if not path.is_file():  # follows symlinks; false for dirs, devices, missing
            raise ImapDraftRefused(f"Attachment is not a regular file: {raw}")
        total += path.stat().st_size
        if total > MAX_ATTACHMENT_BYTES:
            raise ImapDraftRefused(
                f"Attachments are over {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB."
            )
        found.append((path, path.read_bytes()))
    return found


def build_message(account: str, params: dict[str, Any]) -> EmailMessage:
    """Validate *params* like ``gmail_draft`` does and build the message."""
    from openjarvis.connectors.gmail import (
        _DRAFT_MAX_BODY,
        _DRAFT_MAX_SUBJECT,
        GmailConnector,
        GmailDraftRefused,
    )

    try:
        to = GmailConnector._draft_addresses("to", params.get("to") or "", True)
        cc = GmailConnector._draft_addresses("cc", params.get("cc") or "", False)
    except GmailDraftRefused as exc:
        raise ImapDraftRefused(str(exc)) from exc
    subject = str(params.get("subject") or "").strip()
    body = str(params.get("body") or "")
    if "\n" in subject or "\r" in subject:
        raise ImapDraftRefused("'subject' must be one line.")
    if len(subject) > _DRAFT_MAX_SUBJECT:
        raise ImapDraftRefused(f"Subject is over {_DRAFT_MAX_SUBJECT} characters.")
    if not body.strip():
        raise ImapDraftRefused("The body is empty.")
    if len(body) > _DRAFT_MAX_BODY:
        raise ImapDraftRefused(f"Body is over {_DRAFT_MAX_BODY} characters.")
    files = _attachments(params.get("attachments"))

    msg = EmailMessage()
    msg["From"] = account
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    msg["Date"] = format_datetime(datetime.now(timezone.utc))
    msg.set_content(body)
    for path, data in files:
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        maintype, _, subtype = ctype.partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=path.name)
    return msg


def _connected() -> list:
    from openjarvis.connectors.imap import IMAPConnector

    return [a for a in IMAPConnector().accounts() if a.is_connected()]


@ToolRegistry.register("imap_draft")
class ImapDraftTool(GmailDraftTool):
    """Save a draft mail in an IMAP mailbox; the person sends it.

    Inherits ``sink_target`` (unknown recipients are risky) from ``gmail_draft``.
    """

    tool_id = "imap_draft"
    group = "Day and messages"  # not Google: it would inherit "Google/Gmail" from gmail_draft

    def sink_target(self, params: dict, context: Any) -> str | None:
        """Unknown recipients (as ``gmail_draft``), plus every attachment: a file
        leaves the box for the mail server, so the person approves each one."""
        files = params.get("attachments") or []
        files = [files] if isinstance(files, str) else list(files)
        try:
            unknown = super().sink_target(params, context)
        except Exception as exc:  # noqa: BLE001 - undecidable recipients mean ask
            unknown = f"recipients unchecked ({type(exc).__name__})"
        parts = [unknown] if unknown else []
        if files:
            parts.append("attaches " + ", ".join(str(f) for f in files))
        return "; ".join(parts) or None

    def available(self) -> bool:
        try:
            return bool(_connected())
        except (OSError, ValueError):
            return False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Write a plain-text email draft, with optional file attachments, "
                "into the Drafts folder of a connected IMAP mailbox (GMX, Outlook, "
                "...). It is never sent: the person reviews and sends it from "
                "their mail client."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "to": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Recipient email addresses",
                    },
                    "cc": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Cc email addresses",
                    },
                    "subject": {"type": "string", "description": "Subject line"},
                    "body": {"type": "string", "description": "Plain-text body"},
                    "attachments": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Local file paths to attach (20 MB total)",
                    },
                    "account": {
                        "type": "string",
                        "description": (
                            "Mailbox address to draft in; needed only when "
                            "several mailboxes are connected"
                        ),
                    },
                },
                "required": ["to", "body"],
            },
            category="communication",
            # The owner approves every draft (approval_policy.ALWAYS_ASK).
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        def fail(text: str) -> ToolResult:
            return ToolResult(tool_name=self.tool_id, content=text, success=False)

        try:
            accounts = _connected()
            wanted = str(params.get("account") or "").strip().lower()
            if wanted:
                accounts = [
                    a for a in accounts if a._resolve_credentials()[0].lower() == wanted
                ]
            if not accounts:
                return fail("No such connected IMAP mailbox.")
            if len(accounts) > 1:
                names = ", ".join(a._resolve_credentials()[0] for a in accounts)
                return fail(f"Several mailboxes are connected; pass 'account': {names}")
            account = accounts[0]
            msg = build_message(account._resolve_credentials()[0], params)
            folder = account.append_draft(msg.as_bytes())
        except ImapDraftRefused as exc:
            return fail(str(exc))
        except (imaplib.IMAP4.error, OSError, ValueError, RuntimeError) as exc:
            # Message text only: credentials never appear in these.
            return fail(f"IMAP draft failed: {exc}")
        n = len(params.get("attachments") or [])
        return ToolResult(
            tool_name=self.tool_id,
            content=(
                f"Draft saved in '{folder}' with {n} attachment(s). Not sent: "
                "the person reviews and sends it."
            ),
            success=True,
        )
