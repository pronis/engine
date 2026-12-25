"""The user's local time, for grounding prompts in their time zone.

Tools such as mail and calendar servers usually return timestamps in UTC.
Telling the model the user's time zone and current local time lets it
answer "08:54 UTC" as "10:54" for a user in Cairo.

The zone comes from, in order:

1. the request, via the ``X-OpenJarvis-Timezone`` header the web UI sends
   with chat and agent requests (the device's zone, or the one picked in
   Settings);
2. ``[system_prompt] timezone`` in config.toml;
3. the server machine's local zone.

Scheduled and queued work without a request uses the configured default.
One browser's zone is never retained as a process-wide preference.
"""

from __future__ import annotations

import contextvars
import re
from datetime import date, datetime, timedelta, tzinfo
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TIMEZONE_HEADER = "x-openjarvis-timezone"

_request_timezone: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "openjarvis_request_timezone", default=None
)


def valid_timezone(name: Optional[str]) -> Optional[str]:
    """Return ``name`` if it is a known IANA zone, else None."""
    if not name or len(name) > 64:
        return None
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return name


def set_request_timezone(name: Optional[str]) -> contextvars.Token:
    return _request_timezone.set(valid_timezone(name))


def reset_request_timezone(token: contextvars.Token) -> None:
    _request_timezone.reset(token)


def resolve_timezone(configured: str = "") -> tuple[Optional[str], tzinfo]:
    """Return the zone's IANA name (None for an unnamed local zone) and tzinfo."""
    name = _request_timezone.get() or valid_timezone(configured)
    if name:
        return name, ZoneInfo(name)
    local = datetime.now().astimezone().tzinfo
    key = getattr(local, "key", None)
    return key, local  # type: ignore[return-value]


def local_now(configured: str = "") -> datetime:
    """The user's current local time: the one clock every prompt reads."""
    return datetime.now(resolve_timezone(configured)[1])


def _offset(delta: Optional[timedelta]) -> str:
    minutes = int((delta or timedelta()).total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{mins:02d}"


def current_time_section(
    configured: str = "", now: Optional[datetime] = None, *, clock: bool = True
) -> str:
    """A short prompt section with the user's time zone and local time.

    ``clock=False`` names the date only, so the section holds all day: a local
    model reuses its cache only for an unchanged prefix, and chat templates put
    the tools after the system message. The minute then goes on the user's
    message (``sent_at_note``).
    """
    name, zone = resolve_timezone(configured)
    local = (now or local_now(configured)).astimezone(zone)
    label = (
        f"{name} ({_offset(local.utcoffset())})" if name else _offset(local.utcoffset())
    )
    when = (
        f"Their current local time is {local.strftime('%A %Y-%m-%d %H:%M')}. "
        if clock
        else f"Today is {local.strftime('%A %Y-%m-%d')} for them; each of their "
        "messages ends with the local time it was sent. "
    )
    return (
        "## Current Time\n\n"
        f"The user's time zone is {label}. "
        f"{when}"
        "Unless the user asks otherwise, convert timestamps from tools to "
        "the user's time zone and label them with that zone or UTC offset. "
        "Preserve date-only values and all-day event dates. "
        "Anything dated before today has already happened. Your own knowledge "
        "stops at a past date, months or more before today, and is out of date "
        "for anything that changes: dates, events, schedules, versions, "
        "prices, who holds a role. Look those up with a tool, never answer "
        "them from memory. For news, prices, recent events or anything that may "
        "have changed, call web_search before answering when it is offered, and "
        "never say nothing was found without having searched. If you have no "
        "tool this turn, say your answer comes from memory that may be out of "
        "date. Web results mark each "
        "date with how far it is from today, such as [13 days ago]."
    )


def sent_at_note(configured: str = "", now: Optional[datetime] = None) -> str:
    """The line appended to the user's message: their local time of day."""
    local = (now or local_now(configured)).astimezone(resolve_timezone(configured)[1])
    return f"[Sent at {local.strftime('%H:%M')}, the user's local time.]"


def time_note_for(system_prompt_config) -> str:
    """``sent_at_note`` under ``[system_prompt]``, or "" when time is turned off."""
    if system_prompt_config is not None and not getattr(
        system_prompt_config, "include_current_time", True
    ):
        return ""
    return sent_at_note(getattr(system_prompt_config, "timezone", "") or "")


_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "(?P<{}>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(?P<{}>\d{{1,2}})(?:st|nd|rd|th)?"
# "16 November 2026", "November 16, 2026" / "Nov 8, 2026", "2026-11-16"; an ISO
# timestamp ("2026-11-16T10:00") and an already-marked date are left alone.
_DATE = re.compile(
    r"\b(?:"
    + _DAY.format("d1") + r"\s+" + _MONTH.format("m1") + r",?\s+(?P<y1>\d{4})"
    + "|" + _MONTH.format("m2") + r"\s+" + _DAY.format("d2") + r",?\s+(?P<y2>\d{4})"
    + r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})(?![T\d:])"
    + r")\b(?!\s*\[(?:today|tomorrow|yesterday|in \d|\d))",
    re.IGNORECASE,
)


def _how_far(day: date, today: date) -> str:
    days = (day - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    return f"in {days} days" if days > 0 else f"{-days} days ago"


def mark_dates(text: str, today: Optional[date] = None, configured: str = "") -> str:
    """``text`` with each full date followed by how far it is from today.

    A small model reads "deadline 16 November 2026" in a search result and
    calls it tomorrow (Talk, 2026-11-29); the distance is computed here so the
    model never has to.
    """
    today = today or local_now(configured).date()

    def mark(match: re.Match) -> str:
        g = match.groupdict()
        try:
            if g["y3"]:
                day = date(int(g["y3"]), int(g["m3"]), int(g["d3"]))
            else:
                month = _MONTHS[(g["m1"] or g["m2"]).lower()]
                day = date(int(g["y1"] or g["y2"]), month, int(g["d1"] or g["d2"]))
        except ValueError:  # "31 February 2026", "2026-13-01": not a date
            return match.group(0)
        return f"{match.group(0)} [{_how_far(day, today)}]"

    return _DATE.sub(mark, text)
