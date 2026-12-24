"""A model that ignores the loop guard stops getting tools for the rest of the turn.

On 2026-12-21 a gateway turn sent the same `code` call 18 times after the guard
had refused it, each refusal costing a full model round, until max_turns (30)
ended the turn eight minutes in. The guard also refused `code` at its sixth
call: its poll budget counted every tool, not only polling ones.
"""

from __future__ import annotations

import pytest

from openjarvis.agents.loop_guard import (
    LOOP_STOPPED_NOTE,
    LoopGuard,
    LoopGuardConfig,
)
from openjarvis.agents.orchestrator import OrchestratorAgent
from tests.agents.test_orchestrator import _CalculatorStub, _LoopingEngine


def _guard(backend: str, **kwargs) -> LoopGuard:
    guard = LoopGuard(LoopGuardConfig(**kwargs))
    if backend == "python":
        guard._rust_impl = None
    elif guard._rust_impl is None:
        pytest.skip("Rust extension unavailable")
    return guard


@pytest.mark.parametrize("backend", ["python", "rust"])
def test_distinct_calls_to_one_tool_are_never_refused(backend):
    guard = _guard(backend)
    verdicts = [guard.check_call("code", f'{{"src": "step {i}"}}') for i in range(12)]
    assert verdicts and not any(v.blocked or v.warned for v in verdicts)
    assert not guard.stuck


@pytest.mark.parametrize("backend", ["python", "rust"])
def test_the_second_refusal_marks_the_turn_stuck_until_reset(backend):
    guard = _guard(backend, max_identical_calls=1)
    verdicts = [guard.check_call("code", '{"src": "same"}') for _ in range(5)]
    blocked = [i for i, v in enumerate(verdicts) if v.blocked]
    assert len(blocked) >= 2
    assert guard.stuck
    guard.reset()
    assert not guard.stuck


def test_one_refusal_is_not_stuck():
    guard = _guard("python", max_identical_calls=1)
    guard.check_call("code", "{}")
    guard.check_call("code", "{}")  # warned
    assert guard.check_call("code", "{}").blocked
    assert not guard.stuck


def test_zero_switches_the_stop_off():
    guard = _guard("python", max_identical_calls=1, blocks_before_stop=0)
    for _ in range(6):
        guard.check_call("code", "{}")
    assert not guard.stuck


def test_an_ignored_refusal_ends_the_turn_with_an_answer_and_a_note():
    engine = _LoopingEngine(wrap_up="Here is what I found.")
    agent = OrchestratorAgent(engine, "m", tools=[_CalculatorStub()], max_turns=30)
    result = agent.run("compute")
    # 1 run, 1 warned repeat, 2 refusals, then the wrap-up with no tools
    assert len(engine.calls) <= 5
    assert not engine.calls[-1]["tools"]
    assert result.content == "Here is what I found.\n\n" + LOOP_STOPPED_NOTE
    assert result.metadata["loop_stopped"] is True
    assert result.metadata["max_turns_exceeded"] is False


def test_a_failed_wrap_up_after_a_loop_still_says_why():
    engine = _LoopingEngine(fail_wrap_up=True)
    agent = OrchestratorAgent(engine, "m", tools=[_CalculatorStub()], max_turns=30)
    result = agent.run("compute")
    assert result.content == LOOP_STOPPED_NOTE
    assert result.metadata["loop_stopped"] is True


def test_the_box_config_sets_the_stop(tmp_path, monkeypatch):
    from openjarvis.agents import _stubs
    from openjarvis.core.config import JarvisConfig

    config = JarvisConfig()
    config.agent.blocks_before_stop = 0
    monkeypatch.setattr(_stubs, "load_config", lambda: config)
    assert _stubs.loop_guard_config_from_engine().blocks_before_stop == 0


def test_a_refused_call_still_reaches_the_bus_as_a_call():
    """A page draws a tool row only from TOOL_CALL_START: a call the guard refused
    sent none, so the narration before it stayed in the answer, one block with the
    real answer (a Talk turn's fourth and fifth web searches, 2026-12-24)."""
    from openjarvis.core.events import EventBus, EventType

    bus = EventBus(record_history=True)
    engine = _LoopingEngine(wrap_up="Here is what I found.")
    agent = OrchestratorAgent(
        engine, "m", tools=[_CalculatorStub()], max_turns=30, bus=bus
    )
    agent.run("compute")
    asked = sum(1 for c in engine.calls if c["tools"])
    assert asked >= 3  # one run, one warned repeat, at least one refusal
    kinds = [e.event_type for e in bus.history]
    assert kinds.count(EventType.TOOL_CALL_START) == asked
    assert kinds.count(EventType.TOOL_CALL_END) == asked
    ends = [e.data for e in bus.history if e.event_type == EventType.TOOL_CALL_END]
    assert ends[-1]["success"] is False
    assert ends[-1]["result"].startswith("Loop guard:")
