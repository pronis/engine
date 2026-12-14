"""An @jarvis turn whose card was denied stops calling tools and answers (2026-12-14).

The real streaming path with a scripted model that keeps emitting a gated tool call.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.config import SecurityConfig  # noqa: E402
from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.security.taint import (  # noqa: E402
    TaintLabel,
    TaintSet,
    configure_detector,
)
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec  # noqa: E402

RUNS: list[str] = []


class _Search(BaseTool):
    tool_id = "web_search"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="web_search", description="s",
                        parameters={"type": "object", "properties": {}})

    def execute(self, **params) -> ToolResult:
        RUNS.append(json.dumps(params))
        return ToolResult(tool_name="web_search", content="hit")


class _Keeps:
    """Calls web_search with a new query every call while tools are offered."""

    def __init__(self) -> None:
        self.offered: list[bool] = []
        self.last_user = ""

    async def stream_full(self, messages, *, model, **kwargs):
        offered = bool(kwargs.get("tools"))
        self.offered.append(offered)
        if offered:
            n = len(self.offered)
            yield StreamChunk(tool_calls=[{
                "index": 0, "id": f"c{n}", "type": "function",
                "function": {"name": "web_search",
                             "arguments": json.dumps({"q": f"q{n}"})}}],
                finish_reason="tool_calls")
            return
        self.last_user = messages[-1].content
        yield StreamChunk(content="I wanted to search; why did you refuse?")
        yield StreamChunk(finish_reason="stop")


async def _run(engine, monkeypatch, answer: bool, taint: bool, max_turns: int = 12,
               budget: int | None = None):
    RUNS.clear()
    asked: list[str] = []
    monkeypatch.setattr(
        routes, "_confirm_callback_for",
        lambda cfg, bus: (lambda p: asked.append(p) or answer),
    )
    if taint:
        # The lane's taint is what makes web_search need a card.
        monkeypatch.setattr(
            ToolExecutor,
            "begin_session",
            lambda self, content=None: self.reset_taint(
                TaintSet.from_labels(TaintLabel.CHAT)),
        )
    ToolRegistry.register_value("web_search", _Search)
    manager = MagicMock()
    manager.list_messages.return_value = []
    box = SimpleNamespace(memory_files=None, system_prompt=None)
    if budget is not None:
        box.agent = SimpleNamespace(max_turns=max_turns, search_budget=budget)
    app_state = SimpleNamespace(
        config=box, memory_backend=None, channel_backend=None,
        channel_bridge=None, _mcp_clients=[], _mcp_tools_cache=([], {}),
    )
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={"id": "a1", "name": "jarvis-t", "agent_type": "simple",
                      "config": {"model": "m", "mcp_tools": False,
                                 "tools": ["web_search"], "max_turns": max_turns}},
        user_content="look it up", message_id="m1",
        engine=engine, bus=None, app_state=app_state,
    )
    text = ""
    async for frame in response.body_iterator:
        frame = frame.decode() if isinstance(frame, bytes) else frame
        for line in frame.splitlines():
            body = json.loads(line[6:]) if line.startswith("data: {") else {}
            if "choices" in body:
                text += body["choices"][0]["delta"].get("content") or ""
    return text, asked


@pytest.fixture(autouse=True)
def _asks_on():
    configure_detector(SecurityConfig(sink_policy_asks=True))
    yield
    configure_detector(SecurityConfig())


@pytest.mark.asyncio
async def test_a_denial_ends_the_tool_calls_and_the_model_answers(monkeypatch):
    engine = _Keeps()
    text, asked = await _run(engine, monkeypatch, answer=False, taint=True)
    assert len(asked) == 1
    assert RUNS == []
    assert engine.offered == [True, False]
    assert text.endswith("why did you refuse?")
    assert "do not retry" in engine.last_user.lower()


@pytest.mark.asyncio
async def test_the_fourth_web_search_does_not_run(monkeypatch):
    engine = _Keeps()
    text, asked = await _run(engine, monkeypatch, answer=True, taint=False)
    assert asked == []
    assert len(RUNS) == 3
    assert engine.offered[-1] is False
    assert text


@pytest.mark.asyncio
async def test_the_boxes_search_budget_applies(monkeypatch):
    await _run(_Keeps(), monkeypatch, answer=True, taint=False, budget=1)
    assert len(RUNS) == 1
