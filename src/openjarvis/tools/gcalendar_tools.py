"""Executable Google Calendar tools (see GCalendarConnector for what each may do)."""

from __future__ import annotations

from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._google import GoogleReadTool, GoogleTool


class _Calendar(GoogleTool):
    connector = "openjarvis.connectors.gcalendar:GCalendarConnector"
    service = "Google Calendar"
    group = "Google/Calendar"


@ToolRegistry.register("calendar_get_events_today")
class CalendarEventsTodayTool(_Calendar, GoogleReadTool):
    """Today's events (GCalendarConnector.events_today)."""

    tool_id = "calendar_get_events_today"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.events_today(calendar_id=params.get("calendar_id") or "primary")
        )


@ToolRegistry.register("calendar_search_events")
class CalendarSearchTool(_Calendar, GoogleReadTool):
    """Events matching a keyword (GCalendarConnector.search_events)."""

    tool_id = "calendar_search_events"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.search_events(
                query=params.get("query") or "",
                max_results=params.get("max_results", 20),
                calendar_id=params.get("calendar_id") or "primary",
            )
        )


@ToolRegistry.register("calendar_next_meeting")
class CalendarNextMeetingTool(_Calendar, GoogleReadTool):
    """The next timed event (GCalendarConnector.next_meeting)."""

    tool_id = "calendar_next_meeting"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.next_meeting(calendar_id=params.get("calendar_id") or "primary")
        )


@ToolRegistry.register("calendar_add_event")
class CalendarAddEventTool(_Calendar):
    """Add one event, no guests, no emails (GCalendarConnector.add_event)."""

    tool_id = "calendar_add_event"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.add_event(
                title=params.get("title"),
                start=params.get("start"),
                end=params.get("end"),
                description=params.get("description") or "",
                location=params.get("location") or "",
            )
        )
