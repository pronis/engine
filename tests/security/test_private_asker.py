"""A private agent answers someone other than the owner: secret reads ask him (D.131).

The owner's trusted ``@jarvis`` callers run as private managed agents. Without this,
the trust dial's bar approves a read like ``today`` (class ``write`` by default) and
a remembered "always" answers it, so the owner's calendar reached a friend unasked.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from openjarvis.core.config import ApprovalPolicyConfig
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security import talk_scope
from openjarvis.security.approval_gate import ApprovalGate
from openjarvis.security.approval_policy import answer_from_channel
from openjarvis.security.taint import TaintLabel
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    STATUS_APPROVED,
    STATUS_PENDING,
    ApprovalStore,
)

PROMPT = "Allow execution of tool 'today' with args {}?"


class _Day(BaseTool):
    tool_id = "today"
    output_taint = frozenset({TaintLabel.SECRET})

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="today", description="the owner's day")

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="today", content="09:00 Standup", success=True)


@pytest.fixture(autouse=True)
def _owner():
    talk_scope.begin_agent({})
    yield
    talk_scope.begin_agent({})


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


def _gate(store: ApprovalStore, timeout: float = 5.0) -> ApprovalGate:
    # The owner's live dial: interactive and autonomous calls up to `write` run unasked.
    policy = ApprovalPolicyConfig(enabled=True, interactive="write", autonomous="write")
    return ApprovalGate(store=store, timeout=timeout, poll_interval=0.01, policy=policy)


def _seen_then(store: ApprovalStore, status: str, seen: list) -> threading.Thread:
    def run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                seen.append(pending[0])
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@pytest.mark.parametrize("config, label", [
    ({}, ""),
    ({"private": False, "asker": "Ada"}, ""),
    ({"private": True}, talk_scope.SOMEONE_ELSE),
    ({"private": True, "asker": "  Ada · WhatsApp "}, "Ada · WhatsApp"),
    ({"private": True, "asker": "x" * 200}, "x" * 80),
    ({"private": "yes", "asker": "Ada"}, ""),
])
def test_the_asker_is_named_only_for_a_private_agent(config, label) -> None:
    talk_scope.begin_agent(config)
    assert talk_scope.asker() == label


def test_an_owner_run_clears_what_a_friend_run_left() -> None:
    talk_scope.begin_agent({"private": True, "asker": "Ada"})
    talk_scope.begin_agent({"tools": ["today"]})
    assert talk_scope.asker() == ""


def test_the_owner_reads_his_day_with_no_card() -> None:
    asked: list[str] = []
    executor = ToolExecutor([_Day()], interactive=True,
                            confirm_callback=lambda p: asked.append(p) or False)
    result = executor.execute(ToolCall(id="1", name="today", arguments="{}"))
    assert result.success and asked == []


def test_a_friend_reading_his_day_is_put_to_the_gate_and_a_no_stops_it() -> None:
    talk_scope.begin_agent({"private": True, "asker": "Ada"})
    asked: list[str] = []
    executor = ToolExecutor([_Day()], interactive=True,
                            confirm_callback=lambda p: asked.append(p) or False)
    result = executor.execute(ToolCall(id="1", name="today", arguments="{}"))
    assert asked == [PROMPT]
    assert not result.success and "09:00" not in result.content


def test_a_friend_reading_a_tool_that_is_not_secret_is_not_asked() -> None:
    class _Clock(_Day):
        tool_id = "clock"
        output_taint = frozenset()

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="clock", description="the time")

    talk_scope.begin_agent({"private": True})
    asked: list[str] = []
    executor = ToolExecutor([_Clock()], interactive=True,
                            confirm_callback=lambda p: asked.append(p) or False)
    assert executor.execute(ToolCall(id="1", name="clock", arguments="{}")).success
    assert asked == []


def test_neither_the_bar_nor_a_remembered_always_answers_a_friends_call(store) -> None:
    # The owner's own call of the same tool: the bar approves it, as before.
    assert _gate(store, timeout=0.2).confirm(PROMPT) is True
    store.set_permission("tool_call:today", DECISION_ALWAYS_APPROVE, approved=True)
    store.set_permission(
        "tool_call:today#private", DECISION_ALWAYS_APPROVE, approved=True
    )
    talk_scope.begin_agent({"private": True, "asker": "Ada · WhatsApp"})
    assert _gate(store, timeout=0.2).confirm(PROMPT) is False
    # The card was raised and, unanswered, expired: nothing approved it.
    assert store.list_pending() == []


def test_a_friends_card_names_who_asks_and_only_the_owner_answers_it(store) -> None:
    talk_scope.begin_agent({"private": True, "asker": "Ada · WhatsApp"})
    seen: list = []
    answering = _seen_then(store, STATUS_APPROVED, seen)
    assert _gate(store).confirm(PROMPT) is True
    answering.join()
    payload = seen[0].payload
    assert payload["agent"] == "@jarvis for Ada · WhatsApp"
    assert payload["secret"] is True and payload["private"] is True
    assert seen[0].permission_key == "tool_call:today#private"


def test_a_friend_cannot_answer_their_own_card_in_the_chat(store) -> None:
    row = store.queue_action(
        action_type="tool_call", description=PROMPT,
        payload={"tool": "today", "private": True, "secret": True,
                 "origin_channel": "whatsapp", "origin_sender": "ada"},
        permission_key="tool_call:today#private", tier="high")
    assert answer_from_channel(store, channel="whatsapp", sender="ada", text="yes",
                               trust="trusted") is None
    assert store.get_action(row.id).status == STATUS_PENDING


# -- an agent pinned to vaults: the tool may waive its own card (room bots) ----


class _Note(_Day):
    tool_id = "vault_read"

    def __init__(self, waive: object) -> None:
        self._waive = waive

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="vault_read", description="a note",
                        requires_confirmation=True)

    def skips_card(self, params: dict) -> object:
        return self._waive

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="vault_read", content="agenda", success=True)


def test_the_pin_is_set_from_the_config_and_cleared_by_the_next_run() -> None:
    talk_scope.begin_agent({"private": True, "vaults": ["team", 3, ""]})
    assert talk_scope.vaults() == ("team",)
    talk_scope.begin_agent({})
    assert talk_scope.vaults() == ()
    talk_scope.begin_agent({"vaults": "team"})
    assert talk_scope.vaults() == ()


@pytest.mark.parametrize(
    "waive, asked_once", [(True, False), (False, True), ("yes", True)]
)
def test_a_card_is_skipped_only_when_the_tool_answers_true(waive, asked_once) -> None:
    talk_scope.begin_agent({"private": True, "asker": "bot", "vaults": ["team"]})
    asked: list[str] = []
    executor = ToolExecutor([_Note(waive)], interactive=True,
                            confirm_callback=lambda p: asked.append(p) or False)
    result = executor.execute(ToolCall(id="1", name="vault_read", arguments="{}"))
    assert bool(asked) is asked_once
    assert result.success is not asked_once


@pytest.mark.parametrize("config, room", [
    ({"room": "!r:box"}, "!r:box"),
    ({"room": "  !r:box "}, "!r:box"),
    ({"room": "!" + "x" * 200}, ""),  # cut short it would name another room
    ({}, ""),
    ({"room": 7}, ""),
    ({"room": ["!r:box"]}, ""),
])
def test_the_room_is_bound_from_the_agent_config(config, room) -> None:
    talk_scope.begin_agent(config)
    assert talk_scope.room() == room


def test_a_run_without_a_room_clears_the_last_ones() -> None:
    talk_scope.begin_agent({"room": "!r:box"})
    talk_scope.begin_agent({"tools": ["today"]})
    assert talk_scope.room() == ""


@pytest.mark.parametrize("config, tools", [
    ({"context_tools": ["myst_status", 3, ""]}, ("myst_status",)),
    ({"context_tools": "myst_status"}, ()),
    ({}, ()),
])
def test_the_context_tools_are_set_from_the_config(config, tools) -> None:
    talk_scope.begin_agent(config)
    assert talk_scope.context_tools() == tools


def test_a_run_clears_the_last_runs_context_tools() -> None:
    talk_scope.begin_agent({"private": True, "context_tools": ["myst_status"]})
    talk_scope.begin_agent({"tools": ["today"]})
    assert talk_scope.context_tools() == ()
