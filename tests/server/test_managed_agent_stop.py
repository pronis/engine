"""An @jarvis turn the owner stopped ends between steps and writes no wrap-up.

The managed-agent stream took no turn id, so `/v1/chat/stop` found nothing to cut: the
turn ran its remaining tool calls and a wrap-up model call after the owner pressed Stop.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents import turn_stop  # noqa: E402
from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolSpec  # noqa: E402

TURN = "turn-under-test"


class _Probe(BaseTool):
    """A tool the owner stops the turn during, as a long search would be."""

    tool_id = "stop_probe"
    ran = 0

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="a probe",
            parameters={"type": "object", "properties": {}},
        )

    def execute(self, **params) -> ToolResult:
        type(self).ran += 1
        turn_stop.stop(TURN)
        return ToolResult(tool_name=self.tool_id, content="probe says 42")


def _call(n: int) -> StreamChunk:
    return StreamChunk(
        tool_calls=[
            {
                "index": 0,
                "id": f"call-{n}",
                "type": "function",
                "function": {"name": "stop_probe", "arguments": "{}"},
            }
        ],
        finish_reason="tool_calls",
    )


class _Calls:
    """Calls the probe tool whenever it is offered; offered none, answers."""

    def __init__(self) -> None:
        self.calls: list[bool] = []

    async def stream_full(self, messages, *, model, **kwargs):
        offered = bool(kwargs.get("tools"))
        self.calls.append(offered)
        if offered:
            yield _call(len(self.calls))
            return
        yield StreamChunk(content="a wrap-up nobody asked for")
        yield StreamChunk(finish_reason="stop")


class _Talks:
    """Says a word, is stopped, then says more (a model call the stop cut fails)."""

    def __init__(self, fail: bool = False) -> None:
        self.calls, self.fail = 0, fail

    async def stream_full(self, messages, *, model, **kwargs):
        self.calls += 1
        yield StreamChunk(content="first ")
        turn_stop.stop(TURN)
        if self.fail:
            raise RuntimeError("model call cut")
        yield StreamChunk(content="second")
        yield StreamChunk(finish_reason="stop")


async def _run(engine, turn_id: str = TURN, **config) -> tuple[str, list[str]]:
    ToolRegistry.register_value("stop_probe", _Probe)
    _Probe.ran = 0
    manager = MagicMock()
    manager.list_messages.return_value = []
    app_state = SimpleNamespace(
        config=SimpleNamespace(memory_files=None, system_prompt=None),
        memory_backend=None,
        channel_backend=None,
        channel_bridge=None,
        _mcp_clients=[],
        _mcp_tools_cache=([], {}),
    )
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={
            "id": "a1",
            "name": "jarvis-t",
            "agent_type": "simple",
            "config": {
                "model": "m",
                "mcp_tools": False,
                "tools": ["stop_probe"],
                "max_turns": 5,
                **config,
            },
        },
        user_content="go",
        message_id="m1",
        engine=engine,
        bus=None,
        app_state=app_state,
        turn_id=turn_id,
    )
    text, events = "", []
    async for frame in response.body_iterator:
        frame = frame.decode() if isinstance(frame, bytes) else frame
        events += [
            line[7:] for line in frame.splitlines() if line.startswith("event: ")
        ]
        for line in frame.splitlines():
            body = json.loads(line[6:]) if line.startswith("data: {") else {}
            if "choices" in body:
                text += body["choices"][0]["delta"].get("content") or ""
    return text, events


@pytest.mark.asyncio
async def test_a_stop_during_a_tool_call_ends_the_turn_with_no_wrap_up():
    engine = _Calls()
    text, events = await _run(engine)
    assert engine.calls == [True]
    assert (_Probe.ran, text) == (1, "")
    assert events == ["tool_call_start", "tool_call_end"]


@pytest.mark.asyncio
async def test_a_stop_mid_stream_keeps_what_was_said_and_drops_the_rest():
    engine = _Talks()
    text, _ = await _run(engine)
    assert (engine.calls, text) == (1, "first ")


@pytest.mark.asyncio
async def test_a_model_call_the_stop_cut_is_not_reported_as_an_error():
    text, _ = await _run(_Talks(fail=True))
    assert text == "first "


@pytest.mark.asyncio
async def test_a_turn_with_no_id_runs_on_as_before():
    engine = _Calls()
    text, _ = await _run(engine, turn_id="", max_turns=2)
    assert engine.calls == [True, True, False]
    assert text == "a wrap-up nobody asked for"
