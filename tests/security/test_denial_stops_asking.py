"""A denied card ends the asking for the rest of the turn (2026-12-14).

An @jarvis turn kept calling web_search after the owner refused its card: the same
arguments were carded and denied three times. The refusal is now enforced by code.
"""

from __future__ import annotations

import json
from typing import Any, List

import pytest

from openjarvis.core.config import SecurityConfig
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.taint import TaintLabel, TaintSet, configure_detector
from openjarvis.tools._stubs import NOT_APPROVED, BaseTool, ToolExecutor, ToolSpec

CHAT = TaintSet.from_labels(TaintLabel.CHAT)
EXTERNAL = TaintSet.from_labels(TaintLabel.EXTERNAL)


class _Tool(BaseTool):
    tool_id = "t"

    def __init__(self, name: str, confirm: bool = False) -> None:
        self._name = name
        self._confirm = confirm
        self.calls: List[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name, description="t", parameters={},
            requires_confirmation=self._confirm,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name=self._name, content="ok", success=True)


def _call(name: str, q: str = "x") -> ToolCall:
    return ToolCall(id="1", name=name, arguments=json.dumps({"q": q}))


@pytest.fixture(autouse=True)
def _asks_on():
    configure_detector(SecurityConfig(sink_policy_asks=True))
    yield
    configure_detector(SecurityConfig())


def _executor(tool, asked, answer=False, **kw):
    return ToolExecutor(
        [tool], interactive=True,
        confirm_callback=lambda p: asked.append(p) or answer, **kw,
    )


def test_a_denied_sink_policy_card_is_never_raised_again_this_turn():
    asked: List[str] = []
    tool = _Tool("web_search")
    ex = _executor(tool, asked)
    ex.reset_taint(CHAT)
    results = [ex.execute(_call("web_search", f"q{i}")) for i in range(5)]
    assert len(asked) == 1
    assert tool.calls == []
    assert all(not r.success for r in results)
    for later in results[1:]:
        assert "already refused" in later.content
        assert NOT_APPROVED not in later.content
    assert ex.refused is True


def test_a_denied_ordinary_card_stops_every_later_card():
    asked: List[str] = []
    gated, other = _Tool("shell_x", confirm=True), _Tool("web_search")
    ex = ToolExecutor(
        [gated, other], interactive=True,
        confirm_callback=lambda p: asked.append(p) or False,
    )
    ex.reset_taint(CHAT)
    ex.execute(_call("shell_x"))
    later = [ex.execute(_call("shell_x")), ex.execute(_call("web_search")),
             ex.execute(_call("shell_x", "y")), ex.execute(_call("web_search", "z"))]
    assert len(asked) == 1
    assert all("already refused" in r.content for r in later)


def test_a_denied_external_sink_card_stops_the_asking():
    asked: List[str] = []
    tool = _Tool("git_tool")
    ex = _executor(tool, asked, taint_tracking=True)
    ex.reset_taint(EXTERNAL)
    results = [ex.execute(_call("git_tool", f"u{i}")) for i in range(4)]
    assert len(asked) == 1
    assert all(not r.success for r in results)


def test_an_approved_card_does_not_stop_the_asking():
    asked: List[str] = []
    tool = _Tool("web_search")
    ex = _executor(tool, asked, answer=True)
    ex.reset_taint(CHAT)
    for i in range(3):
        assert ex.execute(_call("web_search", f"q{i}")).success
    assert len(asked) == 3 and ex.refused is False


def test_the_next_turn_starts_fresh():
    asked: List[str] = []
    tool = _Tool("web_search")
    ex = _executor(tool, asked)
    ex.reset_taint(CHAT)
    ex.execute(_call("web_search"))
    assert ex.refused
    ex.begin_session(["ok, go"])
    ex.reset_taint(CHAT)
    assert ex.refused is False
    ex.execute(_call("web_search", "again"))
    assert len(asked) == 2


def test_a_call_needing_no_card_is_untouched_after_a_denial():
    asked: List[str] = []
    ex = ToolExecutor(
        [_Tool("web_search"), _Tool("calc")], interactive=True,
        confirm_callback=lambda p: asked.append(p) or False,
    )
    ex.reset_taint(CHAT)
    ex.execute(_call("web_search"))
    assert ex.execute(_call("calc")).success


def test_the_refusal_does_not_invite_a_re_ask():
    assert "asks again" not in NOT_APPROVED
