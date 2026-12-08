"""The user's time zone reaches system prompts."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from openjarvis.core.config import SystemPromptConfig
from openjarvis.prompt.builder import SystemPromptBuilder
from openjarvis.prompt.time_context import (
    current_time_section,
    mark_dates,
    reset_request_timezone,
    set_request_timezone,
    valid_timezone,
)

NOW = datetime(2026, 11, 6, 8, 54, tzinfo=timezone.utc)


@pytest.fixture
def request_tz():
    tokens = []

    def _set(name):
        tokens.append(set_request_timezone(name))

    yield _set
    for token in reversed(tokens):
        reset_request_timezone(token)


def test_request_zone_converts_utc_to_local(request_tz) -> None:
    request_tz("Africa/Cairo")
    section = current_time_section(now=NOW)
    assert "Africa/Cairo (UTC+02:00)" in section
    assert "2026-11-06 10:54" in section
    assert "Unless the user asks otherwise" in section
    assert "Preserve date-only values and all-day event dates" in section


def test_section_says_own_knowledge_is_stale() -> None:
    section = current_time_section("Europe/Berlin", now=NOW)
    assert "stops at a past date" in section
    assert "who holds a role" in section
    assert "Look those up with a tool" in section
    assert "If you have no tool this turn" in section
    assert "memory that may be out of date" in section
    assert "[13 days ago]" in section


def test_request_zone_beats_config(request_tz) -> None:
    request_tz("Asia/Tokyo")
    assert "Asia/Tokyo (UTC+09:00)" in current_time_section("Africa/Cairo", now=NOW)


def test_config_zone_used_without_request_zone() -> None:
    section = current_time_section("America/New_York", now=NOW)
    assert "America/New_York (UTC-05:00)" in section
    assert "2026-11-06 03:54" in section


def test_unknown_zones_are_ignored(request_tz) -> None:
    assert valid_timezone("Not/AZone") is None
    assert valid_timezone("../../etc/passwd") is None
    request_tz("Not/AZone")
    assert "Europe/Berlin" in current_time_section("Europe/Berlin", now=NOW)


def test_builder_appends_time_after_cached_prefix(tmp_path, request_tz) -> None:
    request_tz("Africa/Cairo")
    builder = SystemPromptBuilder(
        "You are Jarvis.", system_prompt_config=SystemPromptConfig()
    )
    prompt = builder.build()
    assert prompt.startswith("You are Jarvis.\n\n## Current Time")
    assert "Africa/Cairo" in prompt
    names = [s.name for s in builder.sections()]
    assert names[-1] == "current_time"


def test_builder_can_turn_time_off() -> None:
    cfg = SystemPromptConfig(include_current_time=False)
    builder = SystemPromptBuilder("You are Jarvis.", system_prompt_config=cfg)
    assert builder.build() == "You are Jarvis."
    assert builder.current_time_section() == ""


@pytest.mark.parametrize("enabled", [True, False])
def test_time_settings_loaded_from_config(tmp_path, enabled):
    from openjarvis.core.config import load_config

    path = tmp_path / "config.toml"
    path.write_text(
        '[system_prompt]\ntimezone = "America/New_York"\n'
        f"include_current_time = {str(enabled).lower()}\n"
    )
    config = load_config(path)
    builder = SystemPromptBuilder("Jarvis", system_prompt_config=config.system_prompt)
    if enabled:
        assert "America/New_York" in builder.current_time_section()
    else:
        assert builder.build() == "Jarvis"


def test_background_runs_use_config_without_a_request() -> None:
    token = set_request_timezone("Africa/Cairo")
    reset_request_timezone(token)
    assert "Europe/Berlin" in current_time_section("Europe/Berlin", now=NOW)


@pytest.mark.parametrize(
    ("zone", "now", "offset", "local"),
    [
        (
            "America/New_York",
            datetime(2026, 7, 6, 8, 54, tzinfo=timezone.utc),
            "UTC-04:00",
            "2026-07-06 04:54",
        ),
        ("Asia/Kolkata", NOW, "UTC+05:30", "2026-11-06 14:24"),
        ("America/St_Johns", NOW, "UTC-03:30", "2026-11-06 05:24"),
    ],
)
def test_dst_and_fractional_offsets(zone, now, offset, local):
    section = current_time_section(zone, now=now)
    assert offset in section
    assert local in section


TODAY = date(2026, 11, 29)


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        ("16 November 2026 FOSDEM 2027: deadline", "16 November 2026 [13 days ago]"),
        ("Nov 8, 2026 · Latest news", "Nov 8, 2026 [21 days ago]"),
        ("Monday, February 1st, 2027 in Brussels", "February 1st, 2027 [in 64 days]"),
        ("opens 2026-11-30.", "2026-11-30 [tomorrow]"),
        ("29 nov. 2026", "29 nov. 2026 [today]"),
        ("Sept 28 2026", "Sept 28 2026 [62 days ago]"),
    ],
)
def test_dates_are_marked_with_their_distance_from_today(text, marked) -> None:
    assert marked in mark_dates(text, TODAY)


@pytest.mark.parametrize(
    "text",
    [
        "at 2026-11-16T10:00:00Z",  # a timestamp: the converter rule above handles it
        "31 February 2026",
        "Feb 6-7",  # no year: no distance to compute
        "16 November 2026 [13 days ago]",  # marked once only
    ],
)
def test_what_is_not_a_full_date_is_left_alone(text) -> None:
    assert mark_dates(text, TODAY) == text


def test_marks_read_the_users_clock(monkeypatch) -> None:
    import openjarvis.prompt.time_context as tc

    monkeypatch.setattr(
        tc, "local_now", lambda configured="": datetime(2026, 11, 29, 21, 14)
    )
    assert mark_dates("16 November 2026") == "16 November 2026 [13 days ago]"
    assert "Sunday 2026-11-29 21:14" in tc.current_time_section("Europe/Brussels")


def test_system_prompt_holds_all_day_and_the_minute_rides_the_user_turn(
    monkeypatch,
) -> None:
    """A local model reuses its cache only for an unchanged prefix, and chat
    templates render the tools after the system message: a minute in the system
    prompt made every chat re-read ~9,800 tokens (558 s on a 4-CPU guest)."""
    from unittest.mock import MagicMock

    from openjarvis.agents._stubs import AgentResult, BaseAgent
    from openjarvis.core.types import Role
    from openjarvis.prompt import time_context

    clock = {"now": datetime(2026, 12, 8, 19, 14, tzinfo=timezone.utc)}

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"] if tz is None else clock["now"].astimezone(tz)

    monkeypatch.setattr(time_context, "datetime", _Clock)

    class _Agent(BaseAgent):
        agent_id = "time_test"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="", turns=1)

    builder = SystemPromptBuilder(
        "You are Jarvis.",
        system_prompt_config=SystemPromptConfig(timezone="Europe/Brussels"),
    )
    agent = _Agent(MagicMock(), "m", prompt_builder=builder)

    first = agent._build_messages("ping")
    clock["now"] = datetime(2026, 12, 8, 19, 24, tzinfo=timezone.utc)
    second = agent._build_messages("pong")

    assert [m.role for m in first] == [Role.SYSTEM, Role.USER]
    assert first[0].content == second[0].content
    assert "Tuesday 2026-12-08" in first[0].content
    assert "20:14" not in first[0].content
    assert first[1].content == "ping\n\n[Sent at 20:14, the user's local time.]"
    assert second[1].content == "pong\n\n[Sent at 20:24, the user's local time.]"


def test_turning_time_off_leaves_the_user_turn_alone() -> None:
    cfg = SystemPromptConfig(include_current_time=False)
    builder = SystemPromptBuilder("You are Jarvis.", system_prompt_config=cfg)
    assert builder.current_time_note() == ""
