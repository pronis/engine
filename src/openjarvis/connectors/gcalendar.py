"""Google Calendar connector — event sync via the Calendar REST API v3.

Uses OAuth 2.0 tokens stored locally (see :mod:`openjarvis.connectors.oauth`).
All network calls are isolated in module-level functions (``_gcal_api_*``)
to make them trivially mockable in tests.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote

import httpx

from openjarvis.connectors._stubs import BaseConnector, Document, SyncStatus
from openjarvis.connectors.google_auth import GoogleRefused, call_with_refresh
from openjarvis.connectors.oauth import (
    GOOGLE_ALL_SCOPES,
    GOOGLE_CALENDAR_SCOPE,
    build_google_auth_url,
    delete_tokens,
    google_connected,
    load_tokens,
    resolve_google_credentials,
    save_tokens,
)
from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.registry import ConnectorRegistry
from openjarvis.tools._stubs import ToolSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_GCAL_API_BASE = "https://www.googleapis.com/calendar/v3"
_GCAL_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
_DEFAULT_CREDENTIALS_PATH = str(DEFAULT_CONFIG_DIR / "connectors" / "gcalendar.json")
# A calendar id goes into a URL path: "primary", an address, or a group id.
_CALENDAR_ID_RE = re.compile(r"[A-Za-z0-9_@#][A-Za-z0-9_.@#-]{0,199}")
# Read-tool caps: the output goes into a small local model's context.
_READ_MAX_RESULTS = 25
_READ_MAX_QUERY = 500
_READ_EVENT_CAP = 1_000
# A keyword search looks this far back and ahead (events.list has no
# "everything" that is also newest-first).
_SEARCH_DAYS_BACK = 30
_SEARCH_DAYS_AHEAD = 365
_NEXT_MEETING_DAYS = 30
_ADD_MAX_TITLE = 300
_ADD_MAX_DESCRIPTION = 5_000
_ADD_MAX_LOCATION = 300

# ---------------------------------------------------------------------------
# Module-level API functions (easy to patch in tests)
# ---------------------------------------------------------------------------


def _gcal_api_user_email(token: str) -> str:
    """Return the authenticated user's email via the Google userinfo endpoint."""
    try:
        resp = httpx.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        resp.raise_for_status()
        return resp.json().get("email", "")
    except Exception:
        return ""


def _events_url(calendar_id: str, event_id: str = "") -> str:
    """A calendar's events URL; a subscribed calendar's id holds "#", which
    unescaped starts the URL fragment (Google then answers 404)."""
    url = f"{_GCAL_API_BASE}/calendars/{quote(calendar_id, safe='@')}/events"
    return f"{url}/{quote(event_id, safe='')}" if event_id else url


def _gcal_api_event_get(token: str, calendar_id: str, event_id: str) -> Dict[str, Any]:
    """Fetch a single calendar event resource."""
    resp = httpx.get(
        _events_url(calendar_id, event_id),
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gcal_api_event_patch(
    token: str,
    calendar_id: str,
    event_id: str,
    body: Dict[str, Any],
) -> Dict[str, Any]:
    """Patch a calendar event with a partial update body."""
    resp = httpx.patch(
        _events_url(calendar_id, event_id),
        headers={"Authorization": f"Bearer {token}"},
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gcal_api_event_insert(token: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Insert one event into the primary calendar; never emails anyone."""
    resp = httpx.post(
        f"{_GCAL_API_BASE}/calendars/primary/events",
        headers={"Authorization": f"Bearer {token}"},
        params={"sendUpdates": "none"},
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gcal_api_calendars_list(token: str) -> Dict[str, Any]:
    """Call the Calendar ``calendarList.list`` endpoint.

    Parameters
    ----------
    token:
        OAuth access token.

    Returns
    -------
    dict
        Raw API response containing an ``items`` list of calendar resources.
    """
    resp = httpx.get(
        f"{_GCAL_API_BASE}/users/me/calendarList",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gcal_api_events_list(
    token: str,
    calendar_id: str,
    *,
    page_token: Optional[str] = None,
    time_min: Optional[str] = None,
    time_max: Optional[str] = None,
    query: Optional[str] = None,
    max_results: int = 250,
) -> Dict[str, Any]:
    """Call the Calendar ``events.list`` endpoint for a single calendar.

    Parameters
    ----------
    token:
        OAuth access token.
    calendar_id:
        Calendar identifier (e.g. ``"primary"``).
    page_token:
        Pagination token from a previous response's ``nextPageToken``.
    time_min:
        Lower bound (exclusive) for an event's end time (RFC3339 timestamp).
        When omitted the API returns all events.
    time_max:
        Upper bound (exclusive) for an event's start time (RFC3339 timestamp).
    query:
        Free-text filter over title, description, location and attendees.
    max_results:
        Events per page.

    Returns
    -------
    dict
        Raw API response containing an ``items`` list and optional
        ``nextPageToken``.
    """
    params: Dict[str, Any] = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": max_results,
    }
    if page_token:
        params["pageToken"] = page_token
    if time_min:
        params["timeMin"] = time_min
    if time_max:
        params["timeMax"] = time_max
    if query:
        params["q"] = query

    resp = httpx.get(
        _events_url(calendar_id),
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _format_event(event: Dict[str, Any]) -> str:
    """Return a human-readable text representation of a calendar event.

    Parameters
    ----------
    event:
        Raw event resource dict from the Calendar API.

    Returns
    -------
    str
        Multi-line formatted text suitable for indexing.
    """
    lines: List[str] = []

    summary = event.get("summary", "(No title)")
    lines.append(f"Title: {summary}")

    # When
    start = event.get("start", {})
    end = event.get("end", {})
    start_str = start.get("dateTime") or start.get("date", "")
    end_str = end.get("dateTime") or end.get("date", "")
    if start_str or end_str:
        lines.append(f"When: {start_str} – {end_str}")

    # Location
    location = event.get("location", "")
    if location:
        lines.append(f"Location: {location}")

    # Organizer
    organizer = event.get("organizer", {})
    organizer_name = organizer.get("displayName") or organizer.get("email", "")
    if organizer_name:
        lines.append(f"Organizer: {organizer_name}")

    # Attendees
    attendees: List[Dict[str, Any]] = event.get("attendees", [])
    if attendees:
        attendee_names = [a.get("displayName") or a.get("email", "") for a in attendees]
        lines.append(f"Attendees: {', '.join(attendee_names)}")

    # Description
    description = event.get("description", "")
    if description:
        lines.append(f"Description: {description}")

    return "\n".join(lines)


def _parse_event_timestamp(event: Dict[str, Any]) -> datetime:
    """Extract the start datetime from an event resource.

    Falls back to :func:`datetime.now` if the field is missing or unparseable.
    """
    start = event.get("start", {})
    date_time_str: str = start.get("dateTime", "")
    date_str: str = start.get("date", "")
    if not date_time_str and not date_str:
        return datetime.now()
    try:
        # RFC3339 — Python 3.11+ fromisoformat handles the trailing 'Z'.
        # For older versions we replace 'Z' with '+00:00'.
        normalized = (date_time_str or date_str).replace("Z", "+00:00")
        return datetime.fromisoformat(normalized)
    except (ValueError, TypeError):
        return datetime.now()


# ---------------------------------------------------------------------------
# GCalendarConnector
# ---------------------------------------------------------------------------


@ConnectorRegistry.register("gcalendar")
class GCalendarConnector(BaseConnector):
    """Connector that syncs events from Google Calendar via the REST API v3.

    Authentication is handled through Google OAuth 2.0.  Tokens are stored
    locally in a JSON credentials file.

    Parameters
    ----------
    credentials_path:
        Path to the JSON file where OAuth tokens are stored.  Defaults to
        ``~/.openjarvis/connectors/gcalendar.json``.
    """

    connector_id = "gcalendar"
    display_name = "Google Calendar"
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
        """Return ``True`` if the credentials carry an access token for this scope."""
        return google_connected(self._credentials_path, GOOGLE_CALENDAR_SCOPE)

    def disconnect(self) -> None:
        """Delete the stored credentials file."""
        delete_tokens(self._credentials_path)

    def auth_url(self) -> str:
        """Return a Google OAuth consent URL requesting ``calendar.readonly`` scope."""
        tokens = load_tokens(self._credentials_path)
        client_id = ""
        if tokens:
            client_id = tokens.get("client_id", "")
        if not client_id:
            return "https://console.cloud.google.com/apis/credentials"
        return build_google_auth_url(
            client_id=client_id,
            scopes=GOOGLE_ALL_SCOPES,
        )

    def handle_callback(self, code: str) -> None:
        """Handle the OAuth callback.

        If *code* looks like a ``client_id:client_secret`` pair (containing
        ``.apps.googleusercontent.com``), persist the client credentials only.
        The browser consent + code→token exchange is owned by the in-process
        server flow (``/v1/connectors/{id}/oauth/start`` → ``/oauth/callback``),
        which writes the real ``access_token`` to every Google credential file.

        The previous daemon-thread browser flow (its own ``localhost:8789``
        callback server) failed silently in the bundled desktop context and is
        intentionally removed here (issue #512).

        Any other *code* is treated as a raw token / auth code.
        """
        code = code.strip()
        if ":" in code and ".apps.googleusercontent.com" in code:
            client_id, client_secret = code.split(":", 1)
            save_tokens(
                self._credentials_path,
                {
                    "client_id": client_id.strip(),
                    "client_secret": client_secret.strip(),
                },
            )
        else:
            # Raw token or auth code
            save_tokens(self._credentials_path, {"token": code})

    def sync(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,
    ) -> Iterator[Document]:
        """Yield :class:`Document` objects for Google Calendar events.

        Fetches all calendars from the calendarList endpoint, then paginates
        through each calendar's events.

        Parameters
        ----------
        since:
            Return events ending after this datetime. Naive values are treated
            as UTC. Defaults to 24 hours ago when ``None``.
        cursor:
            ``nextPageToken`` from a previous sync to resume pagination.
        """
        tokens = load_tokens(self._credentials_path)
        if not tokens:
            return
        if not tokens.get("access_token") and not tokens.get("token"):
            return

        # Fetch list of calendars. call_with_refresh wraps the token read so
        # an expired access_token triggers a one-shot refresh + retry instead
        # of bubbling up a 401.
        calendars_resp = call_with_refresh(
            _gcal_api_calendars_list, self._credentials_path
        )
        calendars: List[Dict[str, Any]] = calendars_resp.get("items", [])

        # Default to 24 hours ago so we don't dump the entire calendar history
        if since is None:
            since = datetime.now(timezone.utc) - timedelta(days=1)
        elif since.tzinfo is not None:
            since = since.astimezone(timezone.utc)
        time_min = since.strftime("%Y-%m-%dT%H:%M:%SZ")

        synced = 0

        for calendar in calendars:
            calendar_id: str = calendar.get("id", "")
            if not calendar_id:
                continue

            page_token: Optional[str] = cursor

            while True:
                try:
                    events_resp = call_with_refresh(
                        _gcal_api_events_list,
                        self._credentials_path,
                        calendar_id,
                        page_token=page_token,
                        time_min=time_min,
                    )
                except httpx.HTTPStatusError as exc:
                    logger.warning(
                        "gcalendar sync skipped a calendar: HTTP %s",
                        exc.response.status_code,
                    )
                    break
                events: List[Dict[str, Any]] = events_resp.get("items", [])

                for event in events:
                    evt_id: str = event.get("id", "")
                    if not evt_id:
                        continue

                    summary: str = event.get("summary", "")
                    organizer: Dict[str, Any] = event.get("organizer", {})
                    organizer_email: str = organizer.get("email", "")
                    attendees: List[Dict[str, Any]] = event.get("attendees", [])
                    participant_emails: List[str] = [
                        a.get("email", "") for a in attendees if a.get("email")
                    ]
                    timestamp = _parse_event_timestamp(event)
                    html_link: Optional[str] = event.get("htmlLink")

                    content = _format_event(event)

                    # Find the self-attendee's response status
                    self_status = ""
                    for att in attendees:
                        if att.get("self"):
                            self_status = att.get("responseStatus", "")
                            break

                    doc = Document(
                        doc_id=f"gcalendar:{evt_id}",
                        source="gcalendar",
                        doc_type="event",
                        content=content,
                        title=summary,
                        author=organizer_email,
                        participants=participant_emails,
                        timestamp=timestamp,
                        url=html_link,
                        metadata={
                            "calendar_id": calendar_id,
                            "event_id": evt_id,
                            "response_status": self_status,
                        },
                    )
                    synced += 1
                    yield doc

                next_page: Optional[str] = events_resp.get("nextPageToken")
                if not next_page:
                    self._last_cursor = None
                    break
                page_token = next_page
                self._last_cursor = next_page

        self._items_synced = synced
        self._last_sync = datetime.now()

    def _get_token(self) -> str:
        tokens = load_tokens(self._credentials_path)
        if not tokens:
            raise RuntimeError("Google Calendar not authenticated")
        token = tokens.get("access_token", tokens.get("token", ""))
        if not token:
            raise RuntimeError("Google Calendar token missing")
        return token

    def accept_event(self, event_id: str, calendar_id: str = "primary") -> None:
        """Accept a calendar invite by setting responseStatus to 'accepted'."""
        token = self._get_token()
        user_email = _gcal_api_user_email(token)
        event = _gcal_api_event_get(token, calendar_id, event_id)
        attendees = event.get("attendees", [])
        updated = []
        found = False
        for att in attendees:
            if att.get("self") or (user_email and att.get("email") == user_email):
                att = {**att, "responseStatus": "accepted"}
                found = True
            updated.append(att)
        if not found and user_email:
            updated.append({"email": user_email, "responseStatus": "accepted"})
        _gcal_api_event_patch(token, calendar_id, event_id, {"attendees": updated})

    def decline_event(self, event_id: str, calendar_id: str = "primary") -> None:
        """Decline a calendar invite by setting responseStatus to 'declined'."""
        token = self._get_token()
        user_email = _gcal_api_user_email(token)
        event = _gcal_api_event_get(token, calendar_id, event_id)
        attendees = event.get("attendees", [])
        updated = []
        found = False
        for att in attendees:
            if att.get("self") or (user_email and att.get("email") == user_email):
                att = {**att, "responseStatus": "declined"}
                found = True
            updated.append(att)
        if not found and user_email:
            updated.append({"email": user_email, "responseStatus": "declined"})
        _gcal_api_event_patch(token, calendar_id, event_id, {"attendees": updated})

    def sync_status(self) -> SyncStatus:
        """Return sync progress from the most recent :meth:`sync` call."""
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            last_sync=self._last_sync,
            cursor=self._last_cursor,
        )

    # ------------------------------------------------------------------
    # Read tools (GET endpoints only)
    # ------------------------------------------------------------------

    def _read_guard(self, calendar_id: Any) -> str:
        if not isinstance(calendar_id, str) or not (
            _CALENDAR_ID_RE.fullmatch(calendar_id) and ".." not in calendar_id
        ):
            raise GoogleRefused(f"Not a valid calendar id: {str(calendar_id)[:40]!r}.")
        if not self.is_connected():
            raise GoogleRefused(
                "Google Calendar is not connected. Connect Google with Google "
                "sign-in first."
            )
        return calendar_id

    def _events(
        self,
        calendar_id: str,
        *,
        time_min: datetime,
        time_max: datetime,
        query: str = "",
        limit: int = _READ_MAX_RESULTS,
    ) -> List[Dict[str, Any]]:
        return call_with_refresh(
            _gcal_api_events_list,
            self._credentials_path,
            calendar_id,
            time_min=time_min.isoformat(),
            time_max=time_max.isoformat(),
            query=query or None,
            max_results=limit,
        ).get("items", [])[:limit]

    @staticmethod
    def _event_rows(events: List[Dict[str, Any]], empty: str) -> str:
        if not events:
            return empty
        rows = [_format_event(e)[:_READ_EVENT_CAP] for e in events]
        return f"{len(rows)} event(s):\n\n" + "\n\n".join(rows)

    def events_today(self, *, calendar_id: str = "primary") -> str:
        """Today's events, midnight to midnight in this machine's time zone."""
        calendar_id = self._read_guard(calendar_id)
        start = (
            datetime.now()
            .astimezone()
            .replace(hour=0, minute=0, second=0, microsecond=0)
        )
        events = self._events(
            calendar_id, time_min=start, time_max=start + timedelta(days=1)
        )
        return self._event_rows(events, "No events today.")

    def search_events(
        self, *, query: str, max_results: Any = 20, calendar_id: str = "primary"
    ) -> str:
        """Events matching *query* from 30 days back to a year ahead."""
        if not isinstance(query, str) or not query.strip():
            raise GoogleRefused("Give a non-empty search query.")
        if len(query) > _READ_MAX_QUERY:
            raise GoogleRefused(f"The query is over {_READ_MAX_QUERY} characters.")
        try:
            limit = max(1, min(_READ_MAX_RESULTS, int(max_results)))
        except (TypeError, ValueError):
            raise GoogleRefused("max_results must be an integer.") from None
        calendar_id = self._read_guard(calendar_id)
        now = datetime.now().astimezone()
        events = self._events(
            calendar_id,
            time_min=now - timedelta(days=_SEARCH_DAYS_BACK),
            time_max=now + timedelta(days=_SEARCH_DAYS_AHEAD),
            query=query.strip(),
            limit=limit,
        )
        return self._event_rows(
            events,
            f"No events matching {query.strip()[:80]!r} in the last "
            f"{_SEARCH_DAYS_BACK} days or the next {_SEARCH_DAYS_AHEAD}.",
        )

    def next_meeting(self, *, calendar_id: str = "primary") -> str:
        """The first timed event that has not started yet (all-day ones skipped)."""
        calendar_id = self._read_guard(calendar_id)
        now = datetime.now().astimezone()
        # events.list filters on an event's END, so one already running comes back.
        for event in self._events(
            calendar_id, time_min=now, time_max=now + timedelta(days=_NEXT_MEETING_DAYS)
        ):
            if _parse_event_timestamp(event).astimezone() > now and event.get(
                "start", {}
            ).get("dateTime"):
                return _format_event(event)[:_READ_EVENT_CAP]
        return f"No timed event in the next {_NEXT_MEETING_DAYS} days."

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Write tool: add one event to the primary calendar. No attendees, no
    # invitations, no edit and no delete: the only request is one insert.
    # ------------------------------------------------------------------

    @staticmethod
    def _when(value: Any, field: str) -> "tuple[str, datetime | date]":
        """``("date", d)`` for YYYY-MM-DD, else ``("dateTime", aware datetime)``."""
        text = value.strip() if isinstance(value, str) else ""
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                return "date", date.fromisoformat(text)
            if text:
                # shortcut: a time with no UTC offset is read in this machine's
                # zone (the staff machine's); upgrade when events need another zone.
                return "dateTime", datetime.fromisoformat(text).astimezone()
        except ValueError:
            pass
        raise GoogleRefused(
            f"{field} must be a date-time like 2026-11-03T14:00:00+01:00 or a "
            "day like 2026-11-03."
        )

    def add_event(
        self,
        *,
        title: str,
        start: str,
        end: str,
        description: str = "",
        location: str = "",
    ) -> str:
        """Add one event to the primary calendar, with no guests and no emails."""
        if not isinstance(title, str) or not title.strip():
            raise GoogleRefused("Give the event a title.")
        fields = {"description": description or "", "location": location or ""}
        if not all(isinstance(v, str) for v in fields.values()):
            raise GoogleRefused("description and location must be text.")
        if (
            len(title) > _ADD_MAX_TITLE
            or len(fields["description"]) > _ADD_MAX_DESCRIPTION
            or len(fields["location"]) > _ADD_MAX_LOCATION
        ):
            raise GoogleRefused(
                f"Limits: title {_ADD_MAX_TITLE}, description "
                f"{_ADD_MAX_DESCRIPTION}, location {_ADD_MAX_LOCATION} characters."
            )
        kind_s, begin = self._when(start, "start")
        kind_e, finish = self._when(end, "end")
        if kind_s != kind_e:
            raise GoogleRefused(
                "start and end must both be a day or both be a date-time."
            )
        if finish < begin:
            raise GoogleRefused("The event cannot end before it starts.")
        if kind_s == "date" and finish == begin:
            # shortcut: Google's all-day end is exclusive, so one day is
            # start == end here; upgrade if multi-day semantics must be exposed.
            finish = begin + timedelta(days=1)
        # Calendar writes need the full calendar scope, the one is_connected checks.
        self._read_guard("primary")
        body: Dict[str, Any] = {
            "summary": " ".join(title.split()),
            "start": {kind_s: begin.isoformat()},
            "end": {kind_e: finish.isoformat()},
        }
        for key, value in fields.items():
            if value.strip():
                body[key] = value.strip()
        try:
            event = call_with_refresh(
                _gcal_api_event_insert, self._credentials_path, body
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GoogleRefused(
                    "Google refused: reconnect Google Calendar to allow adding events."
                ) from exc
            raise
        return (
            f"Added {body['summary']!r} on {begin.isoformat()}.\n"
            f"id: {str(event.get('id', ''))[:100]}\n"
            f"Link: {str(event.get('htmlLink', ''))[:300]}"
        )

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose the MCP tool specs: three reads and one bounded write."""
        return [
            ToolSpec(
                name="calendar_get_events_today",
                description=(
                    "Retrieve all Google Calendar events scheduled for today. "
                    "Returns a list of events with title, time, location, "
                    "and attendees."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "calendar_id": {
                            "type": "string",
                            "description": (
                                "Calendar ID to query. Defaults to 'primary'."
                            ),
                            "default": "primary",
                        },
                    },
                    "required": [],
                },
                category="productivity",
            ),
            ToolSpec(
                name="calendar_search_events",
                description=(
                    "Search Google Calendar events by keyword. "
                    "Matches against event titles, descriptions, and locations."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search term to match against event fields",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of events to return",
                            "default": 20,
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": (
                                "Calendar ID to search. Defaults to 'primary'."
                            ),
                            "default": "primary",
                        },
                    },
                    "required": ["query"],
                },
                category="productivity",
            ),
            ToolSpec(
                name="calendar_next_meeting",
                description=(
                    "Find the next upcoming meeting on the user's Google Calendar. "
                    "Returns title, start time, location, and attendees."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "calendar_id": {
                            "type": "string",
                            "description": (
                                "Calendar ID to query. Defaults to 'primary'."
                            ),
                            "default": "primary",
                        },
                    },
                    "required": [],
                },
                category="productivity",
            ),
            ToolSpec(
                name="calendar_add_event",
                description=(
                    "Add one event to the user's primary Google Calendar. It has "
                    "no guests and sends no invitations; it never changes or "
                    "deletes an event. Times are RFC3339 like "
                    "2026-11-03T14:00:00+01:00, or a day like 2026-11-03 for an "
                    "all-day event."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Event title"},
                        "start": {
                            "type": "string",
                            "description": "Start: date-time or YYYY-MM-DD",
                        },
                        "end": {
                            "type": "string",
                            "description": "End: date-time or YYYY-MM-DD",
                        },
                        "description": {"type": "string", "default": ""},
                        "location": {"type": "string", "default": ""},
                    },
                    "required": ["title", "start", "end"],
                },
                category="productivity",
            ),
        ]
