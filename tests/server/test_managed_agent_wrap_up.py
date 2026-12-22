"""A managed agent's streamed turn always ends on an answer the owner can read.

An @jarvis turn spent all its tool turns and ended with 0 characters (2026-11-15): the
stream loop fell out of `max_turns` with nothing said. It now asks once with no tools.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents.loop_guard import LOOP_STOPPED_NOTE  # noqa: E402
from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolSpec  # noqa: E402


class _Probe(BaseTool):
    tool_id = "wrap_up_probe"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.tool_id, description="a probe",
                        parameters={"type": "object", "properties": {}})

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content="probe says 42")


class _AlwaysCalls:
    """Calls the tool whenever it is offered; offered none, answers `final`."""

    def __init__(
        self, final: str = "the answer is 42", same_args: bool = False
    ) -> None:
        self.final = final
        self.same_args = same_args
        self.calls: list[bool] = []  # per call: were tools offered

    async def stream_full(self, messages, *, model, **kwargs):
        offered = bool(kwargs.get("tools"))
        self.calls.append(offered)
        if offered:
            yield StreamChunk(tool_calls=[{
                "index": 0, "id": f"call-{len(self.calls)}", "type": "function",
                "function": {"name": "wrap_up_probe", "arguments": (
                    "{}" if self.same_args else json.dumps({"n": len(self.calls)}))}}],
                finish_reason="tool_calls")
            return
        if self.final:
            yield StreamChunk(content=self.final)
        yield StreamChunk(finish_reason="stop")


async def _text(engine, agent_config: dict, box_turns: int | None = None,
                box_stop: int | None = None) -> str:
    ToolRegistry.register_value("wrap_up_probe", _Probe)
    manager = MagicMock()
    manager.list_messages.return_value = []
    box = SimpleNamespace(memory_files=None, system_prompt=None)
    if box_turns is not None:
        box.agent = SimpleNamespace(max_turns=box_turns, blocks_before_stop=box_stop)
    app_state = SimpleNamespace(
        config=box, memory_backend=None, channel_backend=None,
        channel_bridge=None, _mcp_clients=[], _mcp_tools_cache=([], {}),
    )
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={"id": "a1", "name": "jarvis-t", "agent_type": "simple",
                      "config": {"model": "m", "mcp_tools": False,
                                 "tools": ["wrap_up_probe"], **agent_config}},
        user_content="what does the probe say?", message_id="m1",
        engine=engine, bus=None, app_state=app_state,
    )
    text = ""
    async for frame in response.body_iterator:
        frame = frame.decode() if isinstance(frame, bytes) else frame
        for line in frame.splitlines():
            body = json.loads(line[6:]) if line.startswith("data: {") else {}
            if "choices" in body:
                text += body["choices"][0]["delta"].get("content") or ""
    return text


@pytest.mark.asyncio
async def test_spent_turns_end_on_an_answer_written_with_no_tools():
    engine = _AlwaysCalls()
    text = await _text(engine, {"max_turns": 3})
    assert engine.calls == [True, True, True, False]
    assert text == "the answer is 42"


@pytest.mark.asyncio
async def test_an_empty_wrap_up_still_says_something():
    text = await _text(_AlwaysCalls(final=""), {"max_turns": 2})
    assert text == routes._NO_ANSWER


@pytest.mark.asyncio
async def test_the_box_cap_applies_when_the_agent_names_none():
    engine = _AlwaysCalls()
    await _text(engine, {}, box_turns=5)
    assert engine.calls == [True] * 5 + [False]


@pytest.mark.asyncio
async def test_calls_after_two_refusals_stop_and_the_reply_says_so():
    # 18 identical calls after the guard refused them, one model round each
    # (2026-12-21): the second refusal ends tool use for the turn.
    engine = _AlwaysCalls(same_args=True)
    text = await _text(engine, {"max_turns": 30})
    assert engine.calls == [True] * 4 + [False]
    assert text == "the answer is 42\n\n" + LOOP_STOPPED_NOTE


@pytest.mark.asyncio
async def test_a_box_stop_of_zero_lets_the_turns_run_out():
    engine = _AlwaysCalls(same_args=True)
    text = await _text(engine, {}, box_turns=6, box_stop=0)
    assert engine.calls == [True] * 6 + [False]
    assert text == "the answer is 42"
