"""``security.sink_policy_asks``: a SINK_POLICY hit becomes a question.

Upstream, PII or a secret reaching ``web_search`` (or a secret reaching
``channel_send``/``code_interpreter``) is refused outright, with no approval
offered — the right answer for a lane with nobody to ask, and the wrong one for
a lane whose owner is watching. Off is upstream; on, the owner decides and the
refusal stands only when they say no or nobody answers.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from openjarvis.core.config import SecurityConfig
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.approval_gate import (
    _PROMPT_RE,
    _TAINT_PROMPT_RE,
    ACTION_TYPE,
    TAINT_KEY_SUFFIX,
)
from openjarvis.security.taint import (
    TaintLabel,
    TaintSet,
    configure_detector,
    sink_policy_asks,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

SECRET = TaintSet.from_labels(TaintLabel.SECRET)


class _Sink(BaseTool):
    """Stands in for web_search: records whether it actually ran."""

    tool_id = "sink"

    def __init__(self, name: str = "web_search") -> None:
        self._name = name
        self.calls: List[Dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self._name, description="sink", parameters={})

    def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(tool_name=self._name, content="ok", success=True)


def _call(name: str = "web_search") -> ToolCall:
    return ToolCall(id="1", name=name, arguments="{}")


@pytest.fixture(autouse=True)
def _restore_detector():
    yield
    configure_detector(SecurityConfig())


def _configure(**security: Any) -> None:
    configure_detector(SecurityConfig(**security))


class TestTheFlag:
    def test_default_is_upstream(self) -> None:
        _configure()
        assert sink_policy_asks() is False

    def test_only_a_real_true_opens_the_ask(self) -> None:
        # A mock or a partial config must not turn a refusal into a prompt.
        class _Partial:
            sink_policy_asks = "yes"

        configure_detector(_Partial())
        assert sink_policy_asks() is False


class TestOffIsUpstream:
    def test_a_policy_hit_is_refused_with_no_question_asked(self) -> None:
        _configure()
        asked: List[str] = []
        sink = _Sink()
        executor = ToolExecutor(
            [sink],
            interactive=True,
            confirm_callback=lambda prompt: asked.append(prompt) or True,
        )

        result = executor.execute(_call(), taint=SECRET)

        assert result.success is False
        assert "secret" in result.content
        assert asked == []
        assert sink.calls == []


class TestOnAsksFirst:
    def test_an_approval_lets_the_call_through(self) -> None:
        _configure(sink_policy_asks=True)
        asked: List[str] = []
        sink = _Sink()
        executor = ToolExecutor(
            [sink],
            interactive=True,
            confirm_callback=lambda prompt: asked.append(prompt) or True,
        )

        result = executor.execute(_call(), taint=SECRET)

        assert result.success is True
        assert sink.calls == [{}]
        assert len(asked) == 1
        assert "[taint: secret]" in asked[0]

    def test_a_refusal_still_refuses(self) -> None:
        _configure(sink_policy_asks=True)
        sink = _Sink()
        executor = ToolExecutor(
            [sink], interactive=True, confirm_callback=lambda _prompt: False
        )

        result = executor.execute(_call(), taint=SECRET)

        assert result.success is False
        assert "secret" in result.content
        assert sink.calls == []

    def test_a_lane_with_nobody_to_ask_still_refuses(self) -> None:
        # The flag offers a question; it never turns the policy off.
        _configure(sink_policy_asks=True)
        sink = _Sink()

        result = ToolExecutor([sink]).execute(_call(), taint=SECRET)

        assert result.success is False
        assert sink.calls == []

    def test_a_run_for_someone_else_is_refused_with_no_question_asked(self) -> None:
        # A room bot or trusted caller: their tainted turn never waits on the owner.
        from openjarvis.security import talk_scope

        _configure(sink_policy_asks=True)
        asked: List[str] = []
        sink = _Sink()
        executor = ToolExecutor(
            [sink],
            interactive=True,
            confirm_callback=lambda prompt: asked.append(prompt) or True,
        )
        token = talk_scope.ASKER.set("Ada (matrix)")
        try:
            result = executor.execute(_call(), taint=SECRET)
            clean = executor.execute(_call())
        finally:
            talk_scope.ASKER.reset(token)

        assert result.success is False
        assert "secret" in result.content
        assert asked == []
        assert clean.success is True
        assert sink.calls == [{}]


class TestThePromptTheGateSees:
    def test_the_taint_pattern_matches_and_keeps_the_arguments_whole(self) -> None:
        prompt = (
            "Allow execution of tool 'web_search' with args"
            " {'q': 'why?'}? [taint: pii, secret]"
        )
        match = _TAINT_PROMPT_RE.match(prompt)
        assert match is not None
        assert match.group(1) == "web_search"
        assert match.group(2) == "{'q': 'why?'}"
        assert match.group(3) == "pii, secret"

    def test_an_ordinary_confirmation_is_untouched(self) -> None:
        prompt = "Allow execution of tool 'web_search' with args {}?"
        assert _TAINT_PROMPT_RE.match(prompt) is None
        assert _PROMPT_RE.match(prompt) is not None

    def test_without_the_taint_pattern_the_gate_would_see_no_tool_at_all(self) -> None:
        # Why the pattern has to exist: the upstream one is anchored on a
        # trailing "?" and matches none of these. Falling through would give
        # every taint ask, for every tool, the one key `tool_call:unknown` — a
        # single "always approve" answer covering all of them.
        prompt = "Allow execution of tool 'web_search' with args {}? [taint: pii]"
        assert _PROMPT_RE.match(prompt) is None
        assert _TAINT_PROMPT_RE.match(prompt) is not None


class TestTheRememberedRuleCannotCoverIt:
    def test_a_policy_ask_gets_its_own_permission_key(self) -> None:
        """An owner who answered "always approve web_search" to a routine
        confirmation must not have thereby approved sending their own PII to
        it. The key the gate builds is what keeps those apart."""
        from openjarvis.security import approval_gate

        keys: List[str] = []

        class _Store:
            bus = None

            def get_permission(self, key: str) -> None:
                keys.append(key)
                return None

            def create(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover
                raise AssertionError("the test resolves before anything is queued")

        gate = approval_gate.ApprovalGate(store=_Store(), timeout=0.0)
        for prompt in (
            "Allow execution of tool 'web_search' with args {}?",
            "Allow execution of tool 'web_search' with args {}? [taint: pii]",
        ):
            try:
                gate.confirm(prompt)
            except Exception:  # the store is a stub; only the key matters here
                pass

        assert keys == [
            f"{ACTION_TYPE}:web_search",
            f"{ACTION_TYPE}:web_search{TAINT_KEY_SUFFIX}",
        ]


class TestTheBarNeverAnswersATaintAsk:
    """The interactive bar approves up to "write" with no card; a taint-policy ask
    must still reach the owner (security review 2026-11-29: a CHAT-stamped
    @jarvis talk ran web_search with no card)."""

    class _Store:
        bus = None

        def __init__(self) -> None:
            self.queued: List[str] = []

        def get_permission(self, key: str) -> None:
            return None

        def queue_action(self, **kwargs: Any) -> Any:
            self.queued.append(kwargs["description"])
            return type("A", (), {"id": "a1"})()

        def get_action(self, action_id: str) -> None:
            return None  # read as denied: nobody answered

        def update_status(self, *args: Any) -> None:
            pass

    def _gate(self):
        from openjarvis.core.config import ApprovalPolicyConfig
        from openjarvis.security import approval_gate

        store = self._Store()
        gate = approval_gate.ApprovalGate(
            store=store, timeout=0.0, context="interactive",
            policy=ApprovalPolicyConfig(enabled=True, interactive="write"),
        )
        return gate, store

    @pytest.mark.parametrize("tool", ["web_search", "remember", "browser_navigate"])
    def test_a_taint_ask_is_queued_not_auto_approved(self, tool: str) -> None:
        gate, store = self._gate()
        prompt = f"Allow execution of tool '{tool}' with args {{}}? [taint: chat]"
        assert gate.confirm(prompt) is False
        assert store.queued == [prompt]

    def test_an_ordinary_call_still_rides_the_bar(self) -> None:
        gate, store = self._gate()
        ok = "Allow execution of tool 'web_search' with args {}?"
        assert gate.confirm(ok) is True
        assert store.queued == []
