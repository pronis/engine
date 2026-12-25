"""Gmail connector — bulk email sync via the Gmail REST API.

Uses OAuth 2.0 tokens stored locally (see :mod:`openjarvis.connectors.oauth`).
All network calls are isolated in module-level functions (``_gmail_api_*``)
to make them trivially mockable in tests.
"""

from __future__ import annotations

import base64
import email.utils
import logging
import random
import re
import time
from datetime import datetime
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Any, Dict, Iterator, List, Optional, Tuple

import httpx

from openjarvis.connectors._stubs import BaseConnector, Document, SyncStatus
from openjarvis.connectors.google_auth import (
    GoogleAuthError,
)
from openjarvis.connectors.google_auth import (
    call_with_refresh as _call_with_refresh,
)
from openjarvis.connectors.oauth import (
    GOOGLE_ALL_SCOPES,
    GOOGLE_GMAIL_SCOPE,
    build_google_auth_url,
    delete_tokens,
    google_connected,
    load_tokens,
    refresh_google_token,
    resolve_google_credentials,
    save_tokens,
    scope_granted,
)
from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.registry import ConnectorRegistry
from openjarvis.tools._stubs import ToolSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
# Gmail ids are hex; anything else never reaches a URL.
_GMAIL_ID_RE = re.compile(r"[0-9a-f]{8,32}")
_RECONNECT_MSG = (
    "Gmail was connected for reading only. Reconnect Gmail to allow moving mail."
)
_RECONNECT_DRAFT_MSG = (
    "Gmail was connected for reading only. Reconnect Gmail to allow writing drafts."
)
_DRAFT_MAX_SUBJECT = 300
_DRAFT_MAX_BODY = 50_000
_DRAFT_MAX_ADDRESSES = 50
# Read-tool caps. Their output goes into a small local model's context, so a
# search/list is at most 25 rows, a message body 4000 characters and a whole
# reply 20000: one huge thread must not push the conversation out of the window.
_READ_MAX_RESULTS = 25
_READ_MAX_QUERY = 500
_READ_BODY_CAP = 4_000
_READ_TOTAL_CAP = 20_000
_READ_HEADER_CAP = 300
_DEFAULT_CREDENTIALS_PATH = str(DEFAULT_CONFIG_DIR / "connectors" / "gmail.json")

# Token refresh is delegated to the shared google_auth helper so Calendar,
# Contacts, Drive, and Tasks get the same one-shot 401 retry. ``GmailAuthError``
# is preserved as a module-level alias for tests/callers that imported it
# under the historical name.
GmailAuthError = GoogleAuthError


class GmailMoveRefused(ValueError):
    """A move the assistant may never make; the text is shown to the model."""


class GmailDraftRefused(ValueError):
    """A draft the assistant may not write; the text is shown to the model."""


class GmailReadRefused(ValueError):
    """A read the assistant may not make; the text is shown to the model."""


def _is_rate_limited(response: httpx.Response) -> bool:
    """Distinguish Google's transient quotas from permission and daily limits."""
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    try:
        payload = response.json()
    except ValueError:
        return False
    error = payload.get("error") if isinstance(payload, dict) else None
    details = error.get("errors", []) if isinstance(error, dict) else []
    return isinstance(details, list) and any(
        isinstance(item, dict)
        and item.get("reason") in {"rateLimitExceeded", "userRateLimitExceeded"}
        for item in details
    )


def _gmail_error_payload(response: httpx.Response) -> Dict[str, Any]:
    """Return the Google error object from a Gmail API error response."""
    try:
        payload = response.json()
    except ValueError:
        return {}
    if not isinstance(payload, dict):
        return {}
    error = payload.get("error")
    if isinstance(error, dict):
        return error
    if "message" in payload or "errors" in payload or "status" in payload:
        return payload
    return {}


def _gmail_error_detail(response: httpx.Response) -> str:
    """Extract a human-readable reason from a Gmail API error body."""
    error = _gmail_error_payload(response)
    if not error:
        return ""
    message = str(error.get("message") or "").strip()
    reason = ""
    details = error.get("errors")
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict) and item.get("reason"):
                reason = str(item["reason"])
                if not message:
                    message = str(item.get("message") or "").strip()
                break
    status = str(error.get("status") or "").strip()
    if not reason and status:
        reason = status
    if message and reason and reason.lower() not in message.lower():
        return f"{message} ({reason})"
    return message or reason


def _is_transient_precondition(response: httpx.Response) -> bool:
    """Detect Google's intermittent 400 ``failedPrecondition`` API glitch.

    Gmail occasionally rejects valid read requests with HTTP 400
    ``failedPrecondition`` / ``"Precondition check failed."``; retrying clears
    it. Permanent precondition failures (such as a Workspace account with
    Gmail disabled) are not retried.
    """
    if response.status_code != 400:
        return False
    error = _gmail_error_payload(response)
    if not error:
        return False
    status = str(error.get("status") or "").upper()
    details = error.get("errors")
    reasons = {
        str(item.get("reason"))
        for item in (details if isinstance(details, list) else [])
        if isinstance(item, dict) and item.get("reason")
    }
    if status != "FAILED_PRECONDITION" and "failedPrecondition" not in reasons:
        return False
    message = str(error.get("message") or "").strip().lower()
    return not message or "precondition" in message


def _raise_for_gmail_status(response: httpx.Response) -> None:
    """Raise an ``HTTPStatusError`` that preserves Gmail's error detail."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = _gmail_error_detail(response)
        if not detail:
            raise
        raise httpx.HTTPStatusError(
            f"{exc} - Gmail API: {detail}",
            request=getattr(response, "request", None),
            response=response,
        ) from exc


def _gmail_get(url: str, token: str, params: Dict[str, str]) -> httpx.Response:
    """Retry idempotent Gmail reads with bounded backoff on transient failures."""
    rate_limit_attempts = 0
    precondition_attempts = 0
    while True:
        response = httpx.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            timeout=30.0,
        )
        if _is_rate_limited(response):
            rate_limit_attempts += 1
            if rate_limit_attempts >= 6:
                raise httpx.HTTPStatusError(
                    "Gmail rate limited after 6 attempts "
                    f"(HTTP {response.status_code})",
                    request=response.request,
                    response=response,
                )
            delay = min(60.0, 2.0**rate_limit_attempts + random.random())
            logger.info("Gmail rate limited; retrying in %.1fs", delay)
            time.sleep(delay)
            continue
        if _is_transient_precondition(response):
            precondition_attempts += 1
            if precondition_attempts >= 3:
                return response
            delay = min(
                10.0,
                0.5 * (2 ** (precondition_attempts - 1)) + random.random(),
            )
            logger.info(
                "Gmail returned a transient precondition failure; retrying in %.1fs",
                delay,
            )
            time.sleep(delay)
            continue
        return response


# ---------------------------------------------------------------------------
# Module-level API functions (easy to patch in tests)
# ---------------------------------------------------------------------------


def _gmail_api_list_messages(
    token: str,
    *,
    page_token: Optional[str] = None,
    query: str = "",
    max_results: int = 0,
) -> Dict[str, Any]:
    """Call the Gmail ``messages.list`` endpoint.

    Parameters
    ----------
    token:
        OAuth access token.
    page_token:
        Pagination token from a previous response's ``nextPageToken``.
    query:
        Gmail search query string (e.g. ``"is:unread"``).
    max_results:
        Page size (``maxResults``); 0 keeps Gmail's default of 100.

    Returns
    -------
    dict
        Raw API response containing ``messages`` list and optional
        ``nextPageToken``.
    """
    params: Dict[str, str] = {}
    if page_token:
        params["pageToken"] = page_token
    if query:
        params["q"] = query
    if max_results:
        params["maxResults"] = str(max_results)

    resp = _gmail_get(f"{_GMAIL_API_BASE}/messages", token, params)
    _raise_for_gmail_status(resp)
    return resp.json()


def _gmail_api_modify_message(
    token: str,
    msg_id: str,
    *,
    add_labels: Optional[List[str]] = None,
    remove_labels: Optional[List[str]] = None,
) -> None:
    """Modify labels on a Gmail message via the ``messages.modify`` endpoint."""
    body: Dict[str, Any] = {}
    if add_labels:
        body["addLabelIds"] = add_labels
    if remove_labels:
        body["removeLabelIds"] = remove_labels
    resp = httpx.post(
        f"{_GMAIL_API_BASE}/messages/{msg_id}/modify",
        headers={"Authorization": f"Bearer {token}"},
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()


def _gmail_api_modify_thread(
    token: str,
    thread_id: str,
    *,
    add_labels: Optional[List[str]] = None,
    remove_labels: Optional[List[str]] = None,
) -> None:
    """Modify labels on every message of a thread (``threads.modify``)."""
    body: Dict[str, Any] = {}
    if add_labels:
        body["addLabelIds"] = add_labels
    if remove_labels:
        body["removeLabelIds"] = remove_labels
    resp = httpx.post(
        f"{_GMAIL_API_BASE}/threads/{thread_id}/modify",
        headers={"Authorization": f"Bearer {token}"},
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()


def _gmail_api_create_draft(
    token: str, raw: str, thread_id: str = ""
) -> Dict[str, Any]:
    """Call ``drafts.create``: saves into Drafts; no send helper exists."""
    message: Dict[str, Any] = {"raw": raw}
    if thread_id:
        message["threadId"] = thread_id
    resp = httpx.post(
        f"{_GMAIL_API_BASE}/drafts",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": message},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gmail_api_list_labels(token: str) -> Dict[str, Any]:
    """Call ``labels.list`` (every system and user label of the mailbox)."""
    resp = httpx.get(
        f"{_GMAIL_API_BASE}/labels",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gmail_api_get_message(
    token: str, msg_id: str, *, fmt: str = "full"
) -> Dict[str, Any]:
    """Fetch a single Gmail message by ID (``full`` format unless *fmt* says so).

    Parameters
    ----------
    token:
        OAuth access token.
    msg_id:
        Gmail message ID string.

    Returns
    -------
    dict
        Raw API response for the message resource.
    """
    resp = _gmail_get(f"{_GMAIL_API_BASE}/messages/{msg_id}", token, {"format": fmt})
    _raise_for_gmail_status(resp)
    return resp.json()


def _gmail_api_get_thread(token: str, thread_id: str) -> Dict[str, Any]:
    """Call ``threads.get`` (``full`` format): every message of a conversation."""
    resp = _gmail_get(
        f"{_GMAIL_API_BASE}/threads/{thread_id}", token, {"format": "full"}
    )
    _raise_for_gmail_status(resp)
    return resp.json()


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _extract_header(headers: List[Dict[str, str]], name: str) -> str:
    """Return the value of the first header matching *name* (case-insensitive)."""
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


class _HTMLTextExtractor(HTMLParser):
    """Strip HTML tags and return readable text using stdlib only.

    Skips <script>, <style>, and <head> contents entirely so CSS rules and
    JS payloads don't pollute the text. Inserts a newline at each block-level
    tag boundary so the downstream chunker still has paragraph-ish breaks
    to split on; without this, a single <div>-wrapped marketing email
    becomes one giant unsplittable chunk.
    """

    # Only paired tags can increase skip depth. Void elements such as
    # <meta> and <link> have no end tag to resume text extraction.
    _SKIP_TAGS = {"script", "style", "head", "title"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "br",
        "li",
        "ul",
        "ol",
        "tr",
        "td",
        "table",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "hr",
        "article",
        "section",
        "header",
        "footer",
        "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: List[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self._BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        text = "".join(self._parts)
        # Collapse runs of horizontal whitespace and excess blank lines so
        # the chunker sees clean paragraphs rather than walls of \n.
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = re.sub(r"\n[ \t]*", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def _html_to_text(html: str) -> str:
    """Convert HTML to plain text. Malformed input returns best-effort output."""
    extractor = _HTMLTextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception:  # noqa: BLE001
        # Parser exceptions still leave partial output in self._parts.
        pass
    return extractor.get_text()


def _decode_body(payload: Dict[str, Any]) -> str:
    """Decode the message body from a Gmail payload dict.

    Multipart messages prefer text/plain. When only text/html is available
    (common for marketing emails), the HTML is stripped to plain text so
    downstream chunkers and embeddings don't ingest raw markup.
    """
    mime_type: str = payload.get("mimeType", "")

    if mime_type.startswith("multipart/"):
        parts: List[Dict[str, Any]] = payload.get("parts", [])
        # Prefer text/plain when both alternatives are present.
        for part in parts:
            if part.get("mimeType", "").startswith("text/plain"):
                return _decode_body(part)
        # Fall back to text/html (which gets stripped at the leaf branch).
        for part in parts:
            if part.get("mimeType", "").startswith("text/html"):
                return _decode_body(part)
        # Last resort: recurse into the first part regardless of type.
        if parts:
            return _decode_body(parts[0])
        return ""

    body_data: str = payload.get("body", {}).get("data", "")
    if not body_data:
        return ""

    # Gmail uses URL-safe base64 without padding
    padded = body_data + "=" * (-len(body_data) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""

    if mime_type.startswith("text/html"):
        return _html_to_text(decoded)
    return decoded


def _parse_date(date_str: str) -> datetime:
    """Parse an RFC 2822 email date string into a :class:`~datetime.datetime`.

    Falls back to :func:`datetime.now` if the string is unparseable.
    """
    if not date_str:
        return datetime.now()
    try:
        return email.utils.parsedate_to_datetime(date_str)
    except Exception:  # noqa: BLE001
        return datetime.now()


def _normalize_addresses(raw: str) -> List[str]:
    """Extract lowercase email addresses from a comma-separated header value.

    Uses :func:`email.utils.getaddresses` so multi-recipient ``To``/``Cc``
    headers are handled correctly. Addresses that fail to parse are dropped.
    """
    if not raw:
        return []
    return [addr.lower() for _, addr in email.utils.getaddresses([raw]) if addr]


# Order matters: a message tagged both SENT and INBOX (rare) reads as SENT,
# the more specific origin. INBOX is last so it acts as the default.
_PRIMARY_LABELS = ("SENT", "DRAFT", "SPAM", "TRASH", "INBOX")


def _select_channel(label_ids: List[str]) -> Optional[str]:
    """Pick the most specific Gmail system folder this message lives in."""
    label_set = set(label_ids)
    for label in _PRIMARY_LABELS:
        if label in label_set:
            return label
    return None


# ---------------------------------------------------------------------------
# GmailConnector
# ---------------------------------------------------------------------------


@ConnectorRegistry.register("gmail")
class GmailConnector(BaseConnector):
    """Connector that syncs emails from Gmail via the REST API.

    Authentication is handled through Google OAuth 2.0.  Tokens are stored
    locally in a JSON credentials file.

    Parameters
    ----------
    credentials_path:
        Path to the JSON file where OAuth tokens are stored.  Defaults to
        ``~/.openjarvis/connectors/gmail.json``.
    """

    connector_id = "gmail"
    display_name = "Gmail"
    auth_type = "oauth"

    def __init__(self, credentials_path: str = "") -> None:
        self._credentials_path = resolve_google_credentials(
            credentials_path or _DEFAULT_CREDENTIALS_PATH
        )
        self._items_synced: int = 0
        self._items_total: int = 0
        self._last_sync: Optional[datetime] = None
        self._last_cursor: Optional[str] = None

    # ------------------------------------------------------------------
    # BaseConnector interface
    # ------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Return ``True`` if a credentials file with a valid access token exists.

        The previous "any non-empty dict counts" check returned True for
        files containing only client_id/client_secret (no actual OAuth
        token), which made `jarvis connect gmail` short-circuit with
        "already connected" before any OAuth flow ran.
        """
        # A token granted only gmail.readonly (connected before gmail.modify
        # was asked) still reads; drafts and moves say to reconnect.
        return any(
            google_connected(self._credentials_path, s)
            for s in (GOOGLE_GMAIL_SCOPE, _GMAIL_SCOPE)
        )

    def disconnect(self) -> None:
        """Delete the stored credentials file."""
        delete_tokens(self._credentials_path)

    def auth_url(self) -> str:
        """Return a Google OAuth consent URL for the shared Google scopes."""
        return build_google_auth_url(
            client_id="",  # placeholder — real client_id from config
            scopes=GOOGLE_ALL_SCOPES,
        )

    def handle_callback(self, code: str) -> None:
        """Handle the OAuth callback by persisting the authorization code.

        In a full implementation this would exchange the code for tokens.
        For now the code is saved directly as the token value.
        """
        save_tokens(self._credentials_path, {"token": code})

    def sync(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,
        query_extra: str = "",
    ) -> Iterator[Document]:
        """Yield :class:`Document` objects for Gmail messages.

        Paginates through the messages.list API and fetches each message's
        full payload to extract headers and body.

        Parameters
        ----------
        since:
            When provided, only messages received after this timestamp are
            returned.  Translated to a Gmail ``after:<epoch>`` search query.
        cursor:
            ``nextPageToken`` from a previous sync to resume pagination.
        query_extra:
            Additional Gmail search operators appended to the base query,
            e.g. ``"is:unread"`` to restrict to unread messages only.
        """
        # Existence check only — the actual access token is reloaded on every
        # API call by _call_with_refresh so a mid-sync refresh is picked up
        # transparently.
        tokens = load_tokens(self._credentials_path)
        if not tokens or not (tokens.get("token") or tokens.get("access_token")):
            return

        # Default to no filter so SENT, labeled, and category-tabbed mail
        # all flow in. The previous "category:primary" default excluded
        # ~95% of a typical mailbox (sent mail, Promotions, Updates, etc.)
        # which made any C2-style "what did I say to X" query impossible.
        query_parts: List[str] = []
        if since is not None:
            # Gmail's after: operator accepts Unix epoch seconds.
            query_parts.append(f"after:{int(since.timestamp())}")
        if query_extra:
            query_parts.append(query_extra)
        query = " ".join(query_parts)

        page_token: Optional[str] = cursor
        synced = 0

        while True:
            list_resp = _call_with_refresh(
                _gmail_api_list_messages,
                self._credentials_path,
                page_token=page_token,
                query=query,
            )
            messages: List[Dict[str, Any]] = list_resp.get("messages", [])

            for msg_stub in messages:
                msg_id: str = msg_stub.get("id", "")
                if not msg_id:
                    continue

                msg = _call_with_refresh(
                    _gmail_api_get_message,
                    self._credentials_path,
                    msg_id,
                )
                payload: Dict[str, Any] = msg.get("payload", {})
                headers: List[Dict[str, str]] = payload.get("headers", [])

                from_header = _extract_header(headers, "From")
                to_header = _extract_header(headers, "To")
                cc_header = _extract_header(headers, "Cc")
                subject = _extract_header(headers, "Subject")
                date_str = _extract_header(headers, "Date")
                rfc_message_id = _extract_header(headers, "Message-ID")

                body = _decode_body(payload)
                timestamp = _parse_date(date_str)

                # Raw header values, exactly as Gmail returned them — preserved
                # so re-normalisation against an updated alias map doesn't need
                # a re-fetch from the API.
                participants_raw: List[str] = [
                    h for h in (from_header, to_header, cc_header) if h
                ]
                # Lowercase email addresses, multi-recipient-aware.
                participants: List[str] = []
                for header in (from_header, to_header, cc_header):
                    participants.extend(_normalize_addresses(header))

                label_ids: List[str] = msg.get("labelIds", [])
                channel = _select_channel(label_ids)
                thread_id: Optional[str] = msg.get("threadId")

                doc = Document(
                    doc_id=f"gmail:{msg_id}",
                    source="gmail",
                    source_id=msg_id,
                    doc_type="email",
                    content=body,
                    title=subject,
                    author=from_header,
                    participants=participants,
                    participants_raw=participants_raw,
                    timestamp=timestamp,
                    thread_id=thread_id,
                    channel=channel,
                    # Deep-link straight to the message. ``msg_id`` is Gmail's
                    # internal hex id, which the ``#all/<id>`` permalink
                    # resolves directly — so citations have a working URL
                    # without relying on _hit_url reconstruction at query time.
                    url=f"https://mail.google.com/mail/u/0/#all/{msg_id}",
                    metadata={
                        "message_id": msg_id,
                        "rfc_message_id": rfc_message_id,
                        "labels": label_ids,
                        "snippet": msg.get("snippet", ""),
                        "history_id": msg.get("historyId", ""),
                        "size_estimate": msg.get("sizeEstimate", 0),
                    },
                )
                synced += 1
                yield doc

            next_page: Optional[str] = list_resp.get("nextPageToken")
            if not next_page:
                self._last_cursor = None
                break
            page_token = next_page
            self._last_cursor = next_page

        self._items_synced = synced
        self._last_sync = datetime.now()

    def _current_token(self) -> str:
        """Return the cached access token (may be expired)."""
        tokens = load_tokens(self._credentials_path)
        if not tokens:
            raise RuntimeError("Gmail not authenticated")
        return tokens.get("token") or tokens.get("access_token") or ""

    def _refresh_token(self) -> str:
        """Refresh the access token using the stored refresh token.

        Raises ``RuntimeError`` if refresh fails (typically because the
        refresh token has been revoked — user must re-authorise).
        """
        new = refresh_google_token(self._credentials_path)
        if not new:
            raise RuntimeError(
                "Gmail token refresh failed — re-run `jarvis connect gmail`"
            )
        return new

    def _call_with_refresh(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Invoke a ``_gmail_api_*`` function with auto-refresh on 401.

        Tries with the cached token first.  If the call raises an
        ``httpx.HTTPStatusError`` with a 401, refresh the access token
        once and retry.  Any other failure propagates unchanged.
        """
        import httpx

        token = self._current_token()
        try:
            return fn(token, *args, **kwargs)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
            token = self._refresh_token()
            return fn(token, *args, **kwargs)

    def archive_message(self, msg_id: str) -> None:
        """Archive a message by removing the INBOX label."""
        self._call_with_refresh(
            _gmail_api_modify_message, msg_id, remove_labels=["INBOX"]
        )

    def move(
        self,
        *,
        label: str,
        message_id: str = "",
        thread_id: str = "",
        archive: bool = False,
    ) -> str:
        """Add *label* (a user label by name, or INBOX), optionally leave INBOX.

        The only label operations ever sent: add one user label or INBOX,
        remove INBOX. Never TRASH/SPAM, never another system label, never
        removing a user label, never creating a label. Returns a status
        sentence; raises :class:`GmailMoveRefused` with text for the model.
        """
        if bool(message_id) == bool(thread_id):
            raise GmailMoveRefused("Give exactly one of message_id or thread_id.")
        target = message_id or thread_id
        if not _GMAIL_ID_RE.fullmatch(target):
            raise GmailMoveRefused(f"Not a valid Gmail id: {target[:40]!r}.")
        tokens = load_tokens(self._credentials_path) or {}
        if not scope_granted(tokens, GOOGLE_GMAIL_SCOPE):
            raise GmailMoveRefused(_RECONNECT_MSG)
        try:
            labels = _call_with_refresh(
                _gmail_api_list_labels, self._credentials_path
            ).get("labels", [])
            user = {lb["name"]: lb["id"] for lb in labels if lb.get("type") == "user"}
            wanted = label.strip()
            if wanted.upper() == "INBOX":
                add_id = "INBOX"
                if archive:
                    raise GmailMoveRefused("Cannot add INBOX and leave INBOX at once.")
            elif wanted in user:
                add_id = user[wanted]
            else:
                raise GmailMoveRefused(
                    f"No user label named {wanted!r}; labels are never created or "
                    "system labels (TRASH, SPAM, SENT, ...) set. Existing user "
                    f"labels: {', '.join(sorted(user)) or '(none)'}."
                )
            remove = ["INBOX"] if archive else []
            if message_id:
                _call_with_refresh(
                    _gmail_api_modify_message,
                    self._credentials_path,
                    target,
                    add_labels=[add_id],
                    remove_labels=remove,
                )
            else:
                _call_with_refresh(
                    _gmail_api_modify_thread,
                    self._credentials_path,
                    target,
                    add_labels=[add_id],
                    remove_labels=remove,
                )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GmailMoveRefused(_RECONNECT_MSG) from exc
            raise
        return f"Moved {target} to {wanted}" + (
            " and out of the inbox." if archive else "."
        )

    @staticmethod
    def _draft_addresses(field: str, value: Any, required: bool) -> str:
        parts = [value] if isinstance(value, str) else list(value or [])
        if any(not isinstance(x, str) or re.search(r"[\r\n]", x) for x in parts):
            raise GmailDraftRefused(f"'{field}' must be plain addresses on one line.")
        pairs = [
            (n, a.strip()) for n, a in email.utils.getaddresses(parts) if n or a.strip()
        ]
        if not pairs and required:
            raise GmailDraftRefused(f"'{field}' needs at least one address.")
        if len(pairs) > _DRAFT_MAX_ADDRESSES:
            raise GmailDraftRefused(f"'{field}' has more than {_DRAFT_MAX_ADDRESSES}.")
        for _, addr in pairs:
            if not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+", addr):
                raise GmailDraftRefused(f"Not a valid email address in '{field}'.")
        return ", ".join(email.utils.formataddr(p) for p in pairs)

    def draft(
        self,
        *,
        to: Any,
        body: str,
        subject: str = "",
        cc: Any = "",
        reply_to_message_id: str = "",
    ) -> str:
        """Save a plain-text draft in Gmail's Drafts folder; it is never sent.

        With *reply_to_message_id* the draft joins that message's thread and
        carries its In-Reply-To / References. Raises :class:`GmailDraftRefused`
        with text for the model.
        """
        to_h = self._draft_addresses("to", to, True)
        cc_h = self._draft_addresses("cc", cc, False)
        subject = (subject or "").strip()
        if re.search(r"[\r\n]", subject):
            raise GmailDraftRefused("'subject' must be one line.")
        if len(subject) > _DRAFT_MAX_SUBJECT:
            raise GmailDraftRefused(f"Subject is over {_DRAFT_MAX_SUBJECT} characters.")
        if not (body or "").strip():
            raise GmailDraftRefused("The body is empty.")
        if len(body) > _DRAFT_MAX_BODY:
            raise GmailDraftRefused(f"Body is over {_DRAFT_MAX_BODY} characters.")
        if reply_to_message_id and not _GMAIL_ID_RE.fullmatch(reply_to_message_id):
            raise GmailDraftRefused(
                f"Not a valid Gmail id: {reply_to_message_id[:40]!r}."
            )
        if not subject and not reply_to_message_id:
            raise GmailDraftRefused("A new mail needs a subject.")
        tokens = load_tokens(self._credentials_path) or {}
        if not scope_granted(tokens, GOOGLE_GMAIL_SCOPE):
            raise GmailDraftRefused(_RECONNECT_DRAFT_MSG)
        try:
            thread_id = ""
            msg = EmailMessage()
            if reply_to_message_id:
                try:
                    orig = _call_with_refresh(
                        _gmail_api_get_message,
                        self._credentials_path,
                        reply_to_message_id,
                    )
                except httpx.HTTPStatusError as exc:
                    if exc.response is not None and exc.response.status_code == 404:
                        raise GmailDraftRefused(
                            f"No message {reply_to_message_id} to reply to."
                        ) from exc
                    raise
                hdrs = orig.get("payload", {}).get("headers", [])
                # Received headers are untrusted too: fold to one line.
                one = lambda n: " ".join(_extract_header(hdrs, n).split())  # noqa: E731
                thread_id = orig.get("threadId", "")
                if not subject:
                    orig_subject = one("Subject")
                    subject = (
                        orig_subject
                        if orig_subject.lower().startswith("re:")
                        else f"Re: {orig_subject}"
                    )
                if one("Message-ID"):
                    msg["In-Reply-To"] = one("Message-ID")
                    msg["References"] = " ".join(
                        x for x in (one("References"), one("Message-ID")) if x
                    )
            msg["To"] = to_h
            if cc_h:
                msg["Cc"] = cc_h
            msg["Subject"] = subject
            msg.set_content(body)
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            created = _call_with_refresh(
                _gmail_api_create_draft, self._credentials_path, raw, thread_id
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GmailDraftRefused(_RECONNECT_DRAFT_MSG) from exc
            raise
        return (
            f"Draft {created.get('id', '')} saved in Gmail's Drafts folder. "
            "It was NOT sent: the person reviews and sends it from Gmail."
        )

    def _read_guard(self) -> None:
        if not self.is_connected():
            raise GmailReadRefused(
                "Gmail is not connected. Connect Gmail with Google sign-in first."
            )

    @staticmethod
    def _format_message(msg: Dict[str, Any], *, body: bool) -> str:
        """Plain text for one message: untrusted headers folded to one line.

        Mail content is returned as text and never interpreted.
        """
        payload = msg.get("payload", {})
        hdrs = payload.get("headers", [])

        def one(name: str) -> str:
            return " ".join(_extract_header(hdrs, name).split())[:_READ_HEADER_CAP]

        lines = [
            f"id: {msg.get('id', '')}  thread: {msg.get('threadId', '')}",
            f"From: {one('From')}",
            f"To: {one('To')}",
            f"Date: {one('Date')}",
            f"Subject: {one('Subject')}",
        ]
        if body:
            text = _decode_body(payload).strip()
            if len(text) > _READ_BODY_CAP:
                text = text[:_READ_BODY_CAP] + f"\n[... cut at {_READ_BODY_CAP} chars]"
            lines.append(f"Body:\n{text}")
        else:
            snippet = " ".join(str(msg.get("snippet", "")).split())
            lines.append(f"Snippet: {snippet[:_READ_HEADER_CAP]}")
        return "\n".join(lines)

    def search(self, *, query: str, max_results: Any = 20) -> str:
        """Read-only: ``messages.list`` then metadata ``messages.get``, one row each."""
        if not isinstance(query, str) or not query.strip():
            raise GmailReadRefused("Give a non-empty search query.")
        if len(query) > _READ_MAX_QUERY:
            raise GmailReadRefused(f"The query is over {_READ_MAX_QUERY} characters.")
        try:
            limit = max(1, min(_READ_MAX_RESULTS, int(max_results)))
        except (TypeError, ValueError):
            raise GmailReadRefused("max_results must be an integer.") from None
        self._read_guard()
        stubs = _call_with_refresh(
            _gmail_api_list_messages,
            self._credentials_path,
            query=query.strip(),
            max_results=limit,
        ).get("messages", [])[:limit]
        rows = []
        for stub in stubs:
            if not _GMAIL_ID_RE.fullmatch(str(stub.get("id", ""))):
                continue
            msg = _call_with_refresh(
                _gmail_api_get_message,
                self._credentials_path,
                stub["id"],
                fmt="metadata",
            )
            rows.append(self._format_message(msg, body=False))
        if not rows:
            return "No messages found."
        return f"{len(rows)} message(s):\n\n" + "\n\n".join(rows)

    def list_unread(self, *, label: str = "INBOX", max_results: Any = 20) -> str:
        """Unread mail, optionally in one label: a search with ``is:unread``."""
        label = (label or "").strip()
        if re.search(r'["\x00-\x1f]', label) or len(label) > 100:
            raise GmailReadRefused("Not a valid label name.")
        query = "is:unread" + (f' label:"{label}"' if label else "")
        return self.search(query=query, max_results=max_results)

    def get_thread(self, *, thread_id: str) -> str:
        """Every message of a conversation, headers and plain-text body."""
        if not isinstance(thread_id, str) or not _GMAIL_ID_RE.fullmatch(thread_id):
            raise GmailReadRefused(f"Not a valid Gmail id: {str(thread_id)[:40]!r}.")
        self._read_guard()
        try:
            thread = _call_with_refresh(
                _gmail_api_get_thread, self._credentials_path, thread_id
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise GmailReadRefused(f"No thread {thread_id}.") from exc
            raise
        messages = thread.get("messages", [])
        out: List[str] = []
        used = 0
        for i, msg in enumerate(messages):
            part = self._format_message(msg, body=True)
            if used + len(part) > _READ_TOTAL_CAP:
                out.append(
                    f"[{len(messages) - i} more message(s) not shown: "
                    f"reply capped at {_READ_TOTAL_CAP} chars]"
                )
                break
            out.append(part)
            used += len(part)
        if not out:
            return "The thread has no messages."
        return f"Thread {thread_id}, {len(messages)} message(s):\n\n" + "\n\n".join(out)

    def sync_status(self) -> SyncStatus:
        """Return sync progress from the most recent :meth:`sync` call."""
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            last_sync=self._last_sync,
            cursor=self._last_cursor,
        )

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose the MCP tool specs for real-time Gmail queries."""
        return [
            ToolSpec(
                name="gmail_search_emails",
                description=(
                    "Search Gmail messages using a query string. "
                    "Supports the same syntax as the Gmail search box "
                    "(e.g. 'from:alice subject:report is:unread')."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Gmail search query",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of emails to return",
                            "default": 20,
                        },
                    },
                    "required": ["query"],
                },
                category="communication",
            ),
            ToolSpec(
                name="gmail_get_thread",
                description=("Retrieve all messages in a Gmail thread by thread ID."),
                parameters={
                    "type": "object",
                    "properties": {
                        "thread_id": {
                            "type": "string",
                            "description": "Gmail thread ID",
                        },
                    },
                    "required": ["thread_id"],
                },
                category="communication",
            ),
            ToolSpec(
                name="gmail_list_unread",
                description=(
                    "List unread Gmail messages, optionally filtered by label."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "label": {
                            "type": "string",
                            "description": "Gmail label to filter by (e.g. 'INBOX')",
                            "default": "INBOX",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of messages to return",
                            "default": 20,
                        },
                    },
                    "required": [],
                },
                category="communication",
            ),
            ToolSpec(
                name="gmail_move",
                description=(
                    "Move a Gmail message or thread to another folder (label): adds "
                    "the label, and with archive=true also takes it out of the "
                    "inbox. This is the only change allowed to mail: no send, "
                    "delete, trash or spam, and other labels are never removed."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "message_id": {"type": "string", "description": "Message id"},
                        "thread_id": {
                            "type": "string",
                            "description": "Thread id (instead of message_id)",
                        },
                        "label": {
                            "type": "string",
                            "description": "Existing user label name, or INBOX",
                        },
                        "archive": {
                            "type": "boolean",
                            "description": "Also remove it from the inbox",
                            "default": False,
                        },
                    },
                    "required": ["label"],
                },
                category="communication",
            ),
            ToolSpec(
                name="gmail_draft",
                description=(
                    "Write a plain-text email draft into the user's Gmail Drafts "
                    "folder, new or as a reply (reply_to_message_id). It is never "
                    "sent: the person reviews and sends it from Gmail."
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
                        "subject": {
                            "type": "string",
                            "description": "Subject; empty on a reply keeps 'Re: ...'",
                        },
                        "body": {"type": "string", "description": "Plain-text body"},
                        "reply_to_message_id": {
                            "type": "string",
                            "description": "Message id to reply to (same thread)",
                        },
                    },
                    "required": ["to", "body"],
                },
                category="communication",
            ),
        ]
