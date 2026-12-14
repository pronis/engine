"""Gmail IMAP connector — reads email via IMAP with app password.

Simpler alternative to the OAuth-based Gmail connector.
Uses Python's built-in imaplib + email modules (no dependencies).

Setup: generate an app password at https://myaccount.google.com/apppasswords
"""

from __future__ import annotations

import email as email_lib
import imaplib
import json
import logging
import os
import re
import ssl
import threading
from collections import OrderedDict
from datetime import datetime
from email.header import decode_header
from email.utils import parsedate_to_datetime
from imaplib import IMAP4
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional

from openjarvis.connectors._stubs import BaseConnector, Document, SyncStatus
from openjarvis.connectors.oauth import delete_tokens, load_tokens, save_tokens
from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.registry import ConnectorRegistry
from openjarvis.tools._stubs import ToolSpec

logger = logging.getLogger(__name__)

_DEFAULT_CREDENTIALS_PATH = str(DEFAULT_CONFIG_DIR / "connectors" / "gmail_imap.json")
_IMAP_TIMEOUT_SECONDS = 30
_SECURITY_TLS = "tls"
_SECURITY_STARTTLS = "starttls"
_UIDVALIDITY_ATTRIBUTE = "_openjarvis_uidvalidity"
# Only the header that names a message: what a sync asks of a UID it has no
# record of before deciding to download the whole message.
_ID_ONLY = "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
_ID_BATCH = 500
# A cached UID whose message had no body text: nothing reaches the store, so
# the store can never vouch for it and only the cache remembers it.
_EMPTY = "empty:"
# What a store-less read (the mail page, the mail watch, every few minutes) already
# downloaded, by (account, UIDVALIDITY, UID): header bytes and body text. A message
# never changes under its UID, so a repeat read asks only for its flags.
_READ: "OrderedDict[tuple[str, str, str], tuple[bytes, str]]" = OrderedDict()
_READ_MAX = 500
_READ_LOCK = threading.Lock()
#: Headers kept verbatim on each message: enough for a reader to tell a person
#: from a list or a robot, and an urgent message from the rest, without the body.
_KEPT_HEADERS = (
    "from",
    "to",
    "cc",
    "subject",
    "date",
    "list-id",
    "list-unsubscribe",
    "list-post",
    "precedence",
    "auto-submitted",
    "importance",
    "x-priority",
    "priority",
    # A sending service's trace, which tells a platform's mail from a person's.
    "feedback-id",
    "return-path",
    "message-id",
)


def _normalize_imap_security(value: str) -> str:
    """Normalize an explicit encrypted IMAP transport mode."""
    normalized = (value or _SECURITY_TLS).strip().lower().replace("-", "")
    if normalized in {"tls", "ssl", "implicit", "implicittls"}:
        return _SECURITY_TLS
    if normalized == "starttls":
        return _SECURITY_STARTTLS
    raise ValueError("IMAP security must be 'tls' or 'starttls'")


def _normalize_imap_port(value: object, security: str) -> int:
    """Return a valid port, defaulting from the selected transport mode."""
    if value is None or value == "":
        return 993 if security == _SECURITY_TLS else 143
    if isinstance(value, bool):
        raise ValueError("IMAP port must be an integer between 1 and 65535")
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("IMAP port must be an integer between 1 and 65535") from exc
    if not 1 <= port <= 65535:
        raise ValueError("IMAP port must be an integer between 1 and 65535")
    return port


def _decode_header(raw: object) -> str:
    """Decode an email header (str or Header) to a safe plain string.

    Real mail can carry raw 8-bit bytes in headers, which makes ``msg.get()``
    return an ``email.header.Header`` (not JSON serializable) and yields bogus
    charsets like ``unknown-8bit``. Coerce to a string, replacing what can't be
    decoded.
    """
    if not raw:
        return ""
    out = []
    for part, enc in decode_header(raw if isinstance(raw, str) else str(raw)):
        if isinstance(part, bytes):
            try:
                out.append(part.decode(enc or "utf-8", errors="replace"))
            except LookupError:
                out.append(part.decode("utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out)


def _extract_text_body(msg: email_lib.message.Message) -> str:
    """Extract plain-text body from an email Message object."""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if ct == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode("utf-8", errors="replace")
        # Fallback: try text/html
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode("utf-8", errors="replace")
        return ""
    payload = msg.get_payload(decode=True)
    if payload:
        return payload.decode("utf-8", errors="replace")
    return ""


def _parse_date(msg: email_lib.message.Message) -> datetime:
    """Parse the Date header, falling back to now."""
    date_str = msg.get("Date", "")
    if not date_str:
        return datetime.now()
    try:
        return parsedate_to_datetime(date_str)
    except Exception:
        return datetime.now()


def _read_uidvalidity(imap: imaplib.IMAP4) -> str:
    """Read the UID generation for the currently selected mailbox."""
    response_type, data = imap.response("UIDVALIDITY")
    if isinstance(response_type, bytes):
        response_type = response_type.decode("ascii", errors="replace")
    if str(response_type).upper() != "UIDVALIDITY" or not data:
        raise IMAP4.error("IMAP server did not provide UIDVALIDITY")

    raw_value = data[-1]
    if isinstance(raw_value, bytes):
        text = raw_value.decode("ascii", errors="strict").strip()
    else:
        text = str(raw_value).strip()
    try:
        value = int(text)
    except (TypeError, ValueError) as exc:
        raise IMAP4.error("IMAP server provided invalid UIDVALIDITY") from exc
    if value <= 0:
        raise IMAP4.error("IMAP server provided invalid UIDVALIDITY")
    return str(value)


@ConnectorRegistry.register("gmail_imap")
class GmailIMAPConnector(BaseConnector):
    """Gmail connector using IMAP + app password.

    No OAuth needed — just an email address and app password.
    """

    connector_id = "gmail_imap"
    display_name = "Gmail (IMAP)"
    auth_type = "oauth"  # Reuses credential storage pattern
    indexed_sources = ("gmail",)
    _default_imap_host = "imap.gmail.com"

    def __init__(
        self,
        email_address: str = "",
        app_password: str = "",
        credentials_path: str = "",
        *,
        imap_host: str = "",
        imap_port: int | None = None,
        imap_security: str = "",
        max_messages: Optional[int] = None,
        unseen_only: bool = False,
    ) -> None:
        self._email = email_address
        self._password = app_password
        self._credentials_path = credentials_path or _DEFAULT_CREDENTIALS_PATH
        self._imap_host = imap_host or self._default_imap_host
        self._imap_port = imap_port
        self._imap_security = imap_security
        # None means "use the persisted validation marker". Direct credentials
        # are not considered connected until a real LOGIN + SELECT succeeds.
        self._credentials_validated: bool | None = None
        # ``None`` means "no cap" — the full inbox is indexed. A positive
        # value is still honored for tests that want a bounded scan.
        self._max_messages = max_messages
        # A reader of what is still unread (a mail triage) asks the server with
        # SEARCH UNSEEN, so its newest N are N unread however many were read.
        self._unseen_only = unseen_only
        self._items_synced = 0
        self._items_total = 0
        # Set on the per-account connectors `accounts()` builds, so one of them
        # never reads the `others` list again.
        self._account_only = False
        # Asked "is this document already stored?" with its stored id. Set by
        # the sync engine, which owns the knowledge store; None (a mail page, a
        # digest) means nothing is skipped. A message is only ever skipped when
        # this says yes, so a sync cut short or an ingest that failed re-fetches.
        self.in_store: Optional[Callable[[str], bool]] = None

    def _stored_id(self, doc_id: str) -> str:
        """The id a document is stored under, from the id `_sync_account` builds."""
        return doc_id

    def _uid_cache_path(self) -> Path:
        """Beside the credentials: which UID of which mailbox became which doc_id."""
        creds = Path(self._credentials_path)
        return creds.with_name(f"{creds.stem}.uids.json")

    def _load_uid_cache(self) -> Dict[str, Dict[str, str]]:
        try:
            data = json.loads(self._uid_cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _message_id(self, msg, em: str, uidvalidity: str, uid_text: str) -> str:
        # A further account's UIDs can repeat the first one's; its address
        # keeps the fallback id apart, the first's stays as it always was.
        return _decode_header(msg.get("Message-ID", "")) or (
            f"{em}:{uidvalidity}:{uid_text}"
            if self._account_only
            else f"{uidvalidity}:{uid_text}"
        )

    def _learn_stored(
        self,
        imap,
        uids: List[bytes],
        fetched: Dict[str, str],
        em: str,
        uidvalidity: str,
    ) -> int:
        """Record each uncached UID whose message the store already holds, from its
        Message-ID alone; returns how many were learned. A cache that is new (the
        first sync after an upgrade) or lost would otherwise download the mailbox."""
        unknown = [
            u for u in uids if u.decode("ascii", errors="replace") not in fetched
        ]
        learned = 0
        for start in range(0, len(unknown), _ID_BATCH):
            try:
                status, data = imap.uid(
                    "FETCH", b",".join(unknown[start : start + _ID_BATCH]), _ID_ONLY
                )
            except (IMAP4.error, OSError) as exc:
                # The full fetch below reconnects; at worst these download as before.
                logger.warning("IMAP %s: Message-ID lookup failed: %s", em, exc)
                return learned
            if status != "OK":
                return learned
            data = data or []
            for at, item in enumerate(data):
                if not (
                    isinstance(item, tuple)
                    and len(item) > 1
                    and isinstance(item[1], bytes)
                ):
                    continue
                # Servers put the UID before the literal or after it.
                after = data[at + 1] if at + 1 < len(data) else b""
                around = (item[0] or b"") + (after if isinstance(after, bytes) else b"")
                match = re.search(rb"\bUID (\d+)", around)
                if not match:
                    continue
                uid_text = match.group(1).decode("ascii")
                msg = email_lib.message_from_bytes(item[1])
                doc_id = f"gmail:{self._message_id(msg, em, uidvalidity, uid_text)}"
                if self.in_store(self._stored_id(doc_id)):
                    fetched[uid_text] = doc_id
                    learned += 1
        return learned

    def _save_uid_cache(self, cache: Dict[str, Dict[str, str]]) -> None:
        path = self._uid_cache_path()
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("IMAP UID cache not saved: %s", exc)

    def _resolve_credentials(self) -> tuple[str, str]:
        """Return (email, password) — direct args take priority."""
        email_address, password, _, _, _, _ = self._resolve_connection()
        return email_address, password

    def _host_for_email(self, email_address: str) -> str:
        """Return the connector's provider host for *email_address*."""
        return self._default_imap_host

    def _resolve_connection(self) -> tuple[str, str, str, int, str, bool]:
        """Resolve credentials and transport settings from args or storage."""
        tokens = load_tokens(self._credentials_path) or {}
        using_direct_credentials = bool(self._email and self._password)
        if using_direct_credentials:
            email_address, password = self._email, self._password
            stored_host = ""
            stored_security = ""
            stored_port = None
        else:
            email_address = str(tokens.get("email", ""))
            password = str(tokens.get("password", ""))
            stored_host = str(tokens.get("imap_host", ""))
            stored_security = str(tokens.get("imap_security", ""))
            stored_port = tokens.get("imap_port")

        host = (
            self._imap_host or stored_host or self._host_for_email(email_address)
        ).strip()
        security = _normalize_imap_security(self._imap_security or stored_security)
        port = _normalize_imap_port(
            self._imap_port if self._imap_port is not None else stored_port,
            security,
        )
        if self._credentials_validated is not None:
            validated = self._credentials_validated
        elif using_direct_credentials:
            validated = False
        else:
            validated = tokens.get("validated") is True
        return email_address, password, host, port, security, validated

    def is_connected(self) -> bool:
        em, pw, host, _, _, validated = self._resolve_connection()
        return bool(em and pw and host and validated)

    def disconnect(self) -> None:
        self._email = ""
        self._password = ""
        self._credentials_validated = False
        delete_tokens(self._credentials_path)

    def auth_url(self) -> str:
        return "https://myaccount.google.com/apppasswords"

    def handle_callback(self, code: str) -> None:
        # code format: "email:password"
        if ":" not in code:
            raise ValueError("Expected credentials in 'email:password' format")
        em, pw = code.split(":", 1)
        self.connect_with_credentials(em, pw)

    def connect_with_credentials(
        self,
        email_address: str,
        app_password: str,
        *,
        imap_host: str = "",
        imap_port: int | None = None,
        imap_security: str = "",
    ) -> None:
        """Validate LOGIN + INBOX access, then persist the connection."""
        email_address = email_address.strip()
        app_password = app_password.strip()
        if not email_address or not app_password:
            raise ValueError("Email address and app password are required")

        host = (imap_host or self._host_for_email(email_address)).strip()
        if not host:
            raise ValueError("An IMAP host is required")
        security = _normalize_imap_security(imap_security)
        port = _normalize_imap_port(imap_port, security)

        imap = self._open_authenticated_imap(
            email_address,
            app_password,
            host,
            port,
            security,
        )
        self._close_imap(imap)

        account = {
            "email": email_address,
            "password": app_password,
            "imap_host": host,
            "imap_port": port,
            "imap_security": security,
            "validated": True,
        }
        # The first account stays flat at the top of the file, as every older
        # reader expects; another address joins `others` beside it.
        stored = load_tokens(self._credentials_path) or {}
        primary = str(stored.get("email", "")).strip().lower()
        others = [
            other
            for other in stored.get("others") or []
            if isinstance(other, dict)
            and str(other.get("email", "")).strip().lower() != email_address.lower()
        ]
        if (
            stored.get("validated") is True
            and primary
            and primary != email_address.lower()
        ):
            save_tokens(
                self._credentials_path, {**stored, "others": [*others, account]}
            )
            return
        save_tokens(
            self._credentials_path,
            {**account, **({"others": others} if others else {})},
        )
        self._email = email_address
        self._password = app_password
        self._imap_host = host
        self._imap_port = port
        self._imap_security = security
        self._credentials_validated = True

    def _make_imap_client(self, host: str, port: int, security: str) -> imaplib.IMAP4:
        """Create a TLS or STARTTLS IMAP client."""
        tls_context = ssl.create_default_context()
        if security == _SECURITY_TLS:
            return imaplib.IMAP4_SSL(
                host,
                port,
                ssl_context=tls_context,
                timeout=_IMAP_TIMEOUT_SECONDS,
            )

        imap = imaplib.IMAP4(host, port, timeout=_IMAP_TIMEOUT_SECONDS)
        try:
            status, _ = imap.starttls(ssl_context=tls_context)
            if status != "OK":
                raise IMAP4.error("IMAP server rejected STARTTLS")
            return imap
        except Exception:
            self._close_imap(imap)
            raise

    def _open_authenticated_imap(
        self,
        email_address: str,
        password: str,
        host: str,
        port: int,
        security: str,
    ) -> imaplib.IMAP4:
        """Open, authenticate, and select INBOX on one IMAP connection."""
        imap = self._make_imap_client(host, port, security)
        try:
            status, _ = imap.login(email_address, password)
            if status != "OK":
                raise IMAP4.error("IMAP login rejected")
            status, _ = imap.select("INBOX", readonly=True)
            if status != "OK":
                raise IMAP4.error("Unable to select INBOX read-only")
            # A UID is meaningful only together with this mailbox generation.
            # Store it on the selected connection so reconnects cannot reuse an
            # old UID against a reset or replaced mailbox.
            setattr(imap, _UIDVALIDITY_ATTRIBUTE, _read_uidvalidity(imap))
            return imap
        except Exception:
            self._close_imap(imap)
            raise

    def _open_imap(self) -> imaplib.IMAP4:
        """Open an authenticated, INBOX-selected IMAP connection."""
        em, pw, host, port, security, _ = self._resolve_connection()
        if not em or not pw or not host:
            raise ValueError("Complete IMAP credentials are required")
        imap = self._open_authenticated_imap(em, pw, host, port, security)
        self._credentials_validated = True
        return imap

    @staticmethod
    def _close_imap(imap: imaplib.IMAP4 | None) -> None:
        """Best-effort logout for normal, failed, and cancelled syncs."""
        if imap is None:
            return
        try:
            imap.logout()
        except Exception:
            try:
                imap.shutdown()
            except Exception:
                pass

    def accounts(self) -> List["GmailIMAPConnector"]:
        """This connector's own account, then one per stored `others` entry."""
        if self._account_only:
            return [self]
        found: List[GmailIMAPConnector] = [self]
        for other in (load_tokens(self._credentials_path) or {}).get("others") or []:
            if not isinstance(other, dict) or other.get("validated") is not True:
                continue
            account = type(self)(
                str(other.get("email", "")),
                str(other.get("password", "")),
                self._credentials_path,
                imap_host=str(other.get("imap_host", "")),
                imap_port=other.get("imap_port"),
                imap_security=str(other.get("imap_security", "")),
                max_messages=self._max_messages,
                unseen_only=self._unseen_only,
            )
            account._account_only = True
            account._credentials_validated = True
            account.in_store = self.in_store
            found.append(account)
        return found

    def mark_seen(self, address: str, uid: str, uidvalidity: str) -> bool:
        """Set ``\\Seen`` on one INBOX message of *address*, so every client
        (Thunderbird on its next sync) shows it read.

        False when no account holds *address* or the mailbox is no longer the
        generation the UID came from. *uid* must be one number: a set such as
        ``1:*`` would mark the whole inbox.
        """
        if not (uid.isdigit() and uidvalidity.isdigit()):
            raise ValueError("uid and uidvalidity must be numbers")
        account = next(
            (
                a
                for a in self.accounts()
                if a._resolve_credentials()[0].lower() == address.lower()
            ),
            None,
        )
        if account is None:
            return False
        imap = account._open_imap()
        try:
            # The sync's connection is read-only; a flag needs INBOX writable.
            status, _ = imap.select("INBOX")
            if status != "OK":
                raise IMAP4.error("Unable to select INBOX")
            if _read_uidvalidity(imap) != uidvalidity:
                return False
            status, _ = imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            return status == "OK"
        finally:
            account._close_imap(imap)

    def sync(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,
    ) -> Iterator[Document]:
        # Address -> whether its login held, for a reader that must tell a
        # refused account from an empty inbox once the sync has run through.
        self.reached: dict[str, bool] = {}
        for account in self.accounts():
            yield from account._sync_account(since=since, cursor=cursor)
            address = account._resolve_credentials()[0]
            if address:
                self.reached[address] = account._credentials_validated is not False

    def _sync_account(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,
    ) -> Iterator[Document]:
        em, pw = self._resolve_credentials()
        if not em or not pw:
            return

        try:
            imap = self._open_imap()
        except (IMAP4.error, OSError, ValueError) as exc:
            if isinstance(exc, (IMAP4.error, ValueError)):
                self._credentials_validated = False
            logger.error("IMAP login failed: %s", exc)
            return

        synced = 0
        unsaved = 0
        skipped = 0
        cache: Dict[str, Dict[str, str]] = {}
        try:
            uidvalidity = str(getattr(imap, _UIDVALIDITY_ATTRIBUTE))
            # SEARCH ALL is deliberate: pipeline dedup makes a complete scan
            # safe while avoiding gaps after an interrupted backfill.
            criterion = "UNSEEN" if self._unseen_only else "ALL"
            status, data = imap.uid("SEARCH", None, criterion)
            if status != "OK" or not data or data[0] is None:
                logger.error("IMAP UID SEARCH %s failed: %s", criterion, status)
                return
            message_uids = data[0].split() if data[0] else []
            self._items_total = len(message_uids)
            # What an earlier sync already turned into stored documents is not
            # downloaded again: RFC822 is the whole message with attachments.
            # The cache keys on the mailbox generation, so a new one starts over.
            cache_key = f"{em}|{uidvalidity}"
            cache = self._load_uid_cache()
            for stale in [
                k for k in cache if k.startswith(f"{em}|") and k != cache_key
            ]:
                del cache[stale]
            fetched = cache.setdefault(cache_key, {})
            ordered = list(reversed(message_uids))
            if self._max_messages is not None and self._max_messages > 0:
                ordered = ordered[: self._max_messages]
            if self.in_store is not None:
                unsaved += self._learn_stored(imap, ordered, fetched, em, uidvalidity)

            max_reconnects = 5
            consecutive_reconnects = 0
            index = 0
            while index < len(ordered):
                message_uid = ordered[index]
                kept = fetched.get(message_uid.decode("ascii", errors="replace"))
                if (
                    kept
                    and self.in_store is not None
                    and (
                        kept.startswith(_EMPTY) or self.in_store(self._stored_id(kept))
                    )
                ):
                    skipped += 1
                    index += 1
                    continue
                uid_text = message_uid.decode("ascii", errors="replace")
                read_key = (em, uidvalidity, uid_text)
                with _READ_LOCK:
                    known = _READ.get(read_key) if self.in_store is None else None
                body = None
                try:
                    if known is not None:
                        status, msg_data = imap.uid("FETCH", message_uid, "(FLAGS)")
                        line = next(
                            (i for i in msg_data or [] if isinstance(i, bytes)), None
                        )
                        if status != "OK" or line is None:
                            index += 1
                            continue
                        flags = imaplib.ParseFlags(line)
                        seen = b"\\Seen" in flags
                        flagged = b"\\Flagged" in flags
                        msg = email_lib.message_from_bytes(known[0])
                        body = known[1]
                    else:
                        status, msg_data = imap.uid(
                            "FETCH", message_uid, "(FLAGS RFC822)"
                        )
                        message_record = next(
                            (
                                item
                                for item in msg_data or []
                                if isinstance(item, tuple)
                                and len(item) > 1
                                and isinstance(item[1], bytes)
                            ),
                            None,
                        )
                        if status != "OK" or message_record is None:
                            index += 1
                            continue
                        raw = message_record[1]
                        # INBOX is selected read-only, so this FETCH never sets \Seen.
                        flags = imaplib.ParseFlags(message_record[0])
                        seen = b"\\Seen" in flags
                        # A star: the owner keeping a mail on purpose.
                        flagged = b"\\Flagged" in flags
                        msg = email_lib.message_from_bytes(raw)
                except (IMAP4.abort, OSError) as exc:
                    if consecutive_reconnects >= max_reconnects:
                        logger.error(
                            "IMAP sync stopping after %d reconnect attempts: %s",
                            consecutive_reconnects,
                            exc,
                        )
                        break
                    consecutive_reconnects += 1
                    logger.warning(
                        "IMAP connection dropped (%s); reconnecting %d/%d",
                        exc,
                        consecutive_reconnects,
                        max_reconnects,
                    )
                    self._close_imap(imap)
                    imap = None
                    try:
                        imap = self._open_imap()
                    except (IMAP4.error, OSError, ValueError) as reconnect_exc:
                        logger.error("IMAP reconnect failed: %s", reconnect_exc)
                        break
                    reconnected_uidvalidity = str(getattr(imap, _UIDVALIDITY_ATTRIBUTE))
                    if reconnected_uidvalidity != uidvalidity:
                        logger.error(
                            "IMAP UIDVALIDITY changed from %s to %s during sync; "
                            "stopping before reusing stale UIDs",
                            uidvalidity,
                            reconnected_uidvalidity,
                        )
                        break
                    continue
                except Exception:
                    index += 1
                    continue

                subject = _decode_header(msg.get("Subject", ""))
                sender = _decode_header(msg.get("From", ""))
                to = _decode_header(msg.get("To", ""))
                if body is None:
                    body = _extract_text_body(msg)
                    if self.in_store is None:
                        head = re.split(rb"\r?\n\r?\n", raw, maxsplit=1)[0]
                        with _READ_LOCK:
                            _READ[read_key] = (head + b"\r\n\r\n", body)
                            while len(_READ) > _READ_MAX:
                                _READ.popitem(last=False)
                timestamp = _parse_date(msg)
                message_id = self._message_id(msg, em, uidvalidity, uid_text)

                synced += 1
                index += 1
                consecutive_reconnects = 0
                fetched[uid_text] = (
                    "" if body.strip() else _EMPTY
                ) + f"gmail:{message_id}"
                unsaved += 1
                if unsaved >= 100:
                    self._save_uid_cache(cache)
                    unsaved = 0
                yield Document(
                    doc_id=f"gmail:{message_id}",
                    source="gmail",
                    doc_type="email",
                    content=body,
                    title=subject,
                    author=sender,
                    participants=[
                        address.strip()
                        for address in (to or "").split(",")
                        if address.strip()
                    ],
                    timestamp=timestamp,
                    thread_id=_decode_header(msg.get("In-Reply-To", "")),
                    url="https://mail.google.com/mail/u/0/#inbox",
                    metadata={
                        "message_id": message_id,
                        "imap_uid": uid_text,
                        "imap_uidvalidity": uidvalidity,
                        "account": em,
                        "seen": seen,
                        "flagged": flagged,
                        "headers": {
                            name: " ".join(_decode_header(msg.get(name)).split())
                            for name in _KEPT_HEADERS
                            if msg.get(name)
                        },
                    },
                )
        finally:
            self._close_imap(imap)
            self._items_synced = synced
            if unsaved:
                self._save_uid_cache(cache)
            if skipped:
                logger.info(
                    "IMAP %s: %d messages already stored, not downloaded", em, skipped
                )

    def sync_status(self) -> SyncStatus:
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            items_total=self._items_total,
        )

    def mcp_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="gmail_search_emails",
                description="Search Gmail messages by keyword.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query",
                        },
                    },
                    "required": ["query"],
                },
                category="communication",
            ),
            ToolSpec(
                name="gmail_list_unread",
                description="List recent unread emails.",
                parameters={
                    "type": "object",
                    "properties": {
                        "max_results": {
                            "type": "integer",
                            "description": "Max results",
                            "default": 10,
                        },
                    },
                },
                category="communication",
            ),
        ]
