"""Both sides of the ``server.stream_events`` flag on the agent stream branch.

Off (default): one content chunk after the whole turn, no named SSE events.
On: the agent's lifecycle events interleave with the content chunks.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.core.config import ServerConfig  # noqa: E402
from openjarvis.core.events import EventBus, EventType  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.server.models import ChatCompletionRequest  # noqa: E402
from openjarvis.server.routes import _handle_agent_stream  # noqa: E402

CONTENT = "It is 72 degrees in Brussels."

LIFECYCLE_EVENTS = [
    "agent_turn_start",
    "inference_start",
    "inference_end",
    "tool_call_start",
    "tool_call_end",
]


class _ToolBearingAgent:
    """Agent that publishes a full tool-bearing turn on the bus, then answers."""

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._model = "configured-model"

    def run(self, input_text, context=None):  # noqa: ARG002
        self._bus.publish(EventType.AGENT_TURN_START, {"agent": "orchestrator"})
        self._bus.publish(EventType.INFERENCE_START, {"model": self._model})
        self._bus.publish(EventType.INFERENCE_END, {"model": self._model})
        self._bus.publish(
            EventType.TOOL_CALL_START,
            {"tool": "weather", "arguments": {"city": "Brussels"}},
        )
        self._bus.publish(
            EventType.TOOL_CALL_END,
            {"tool": "weather", "success": True},
        )
        return AgentResult(
            content=CONTENT,
            tool_results=[
                ToolResult(tool_name="weather", content="72 degrees", success=True)
            ],
            metadata={
                "prompt_tokens": 10,
                "completion_tokens": 12,
                "total_tokens": 22,
            },
        )


def _request() -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model="requested-model",
        messages=[{"role": "user", "content": "What's the weather?"}],
        stream=True,
    )


def _frames(stream_events: bool) -> list[str]:
    bus = EventBus()
    agent = _ToolBearingAgent(bus)
    config = SimpleNamespace(server=ServerConfig(stream_events=stream_events))

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            agent,
            "requested-model",
            _request(),
            None,
            bus=bus,
            app_config=config,
        )
        return [frame async for frame in response.body_iterator]

    return asyncio.run(collect())


def _named_events(frames: list[str]) -> list[str]:
    return [
        f.split("\n", 1)[0].removeprefix("event: ")
        for f in frames
        if f.startswith("event: ")
    ]


def _content_chunks(frames: list[str]) -> list[str]:
    chunks = []
    for frame in frames:
        if not frame.startswith("data: {"):
            continue
        payload = json.loads(frame.removeprefix("data: ").strip())
        delta = payload["choices"][0]["delta"]
        if delta.get("content"):
            chunks.append(delta["content"])
    return chunks


def _finish_frame(frames: list[str]) -> dict:
    for frame in frames:
        if not frame.startswith("data: {"):
            continue
        payload = json.loads(frame.removeprefix("data: ").strip())
        if payload["choices"][0].get("finish_reason") == "stop":
            return payload
    raise AssertionError("no finish chunk in stream")


def _role_delta(frame: str) -> str:
    payload = json.loads(frame.removeprefix("data: ").strip())
    delta = payload["choices"][0]["delta"]
    assert not delta.get("content")
    return delta.get("role")


def test_flag_defaults_off():
    assert ServerConfig().stream_events is False


def test_flag_off_keeps_todays_frame_sequence():
    frames = _frames(stream_events=False)

    # Only the tool calls: the app reads a made picture's name from tool_call_end.
    assert _named_events(frames) == ["tool_call_start", "tool_call_end"]
    # Role chunk, the two tool events, the whole answer as one content chunk,
    # finish, DONE.
    assert len(frames) == 6
    assert _role_delta(frames[0]) == "assistant"
    assert _content_chunks(frames) == [CONTENT]
    assert frames[-1] == "data: [DONE]\n\n"
    assert _finish_frame(frames)["usage"]["total_tokens"] == 22


def test_flag_on_interleaves_named_lifecycle_events():
    frames = _frames(stream_events=True)

    assert _named_events(frames)[: len(LIFECYCLE_EVENTS)] == LIFECYCLE_EVENTS
    # The role chunk still opens the stream and [DONE] still closes it.
    assert _role_delta(frames[0]) == "assistant"
    assert frames[-1] == "data: [DONE]\n\n"
    # Content is streamed in pieces now, and every named event precedes it.
    content_chunks = _content_chunks(frames)
    assert len(content_chunks) > 1
    assert "".join(content_chunks) == CONTENT
    first_content = next(
        i for i, f in enumerate(frames) if _content_chunks([f])
    )
    last_event = max(i for i, f in enumerate(frames) if f.startswith("event: "))
    assert last_event < first_content
    # Same finish-chunk usage key as the flag-off path.
    assert _finish_frame(frames)["usage"]["total_tokens"] == 22


def test_flag_on_still_records_the_completed_exchange():
    bus = EventBus()
    agent = _ToolBearingAgent(bus)
    recorded: list[dict] = []
    bus.subscribe(EventType.CHAT_EXCHANGE_COMPLETED, lambda e: recorded.append(e.data))
    config = SimpleNamespace(server=ServerConfig(stream_events=True))

    async def collect() -> None:
        response = await _handle_agent_stream(
            agent,
            "requested-model",
            _request(),
            None,
            bus=bus,
            app_config=config,
        )
        async for _ in response.body_iterator:
            pass

    asyncio.run(collect())

    assert recorded == [
        {
            "user_text": "What's the weather?",
            "assistant_text": CONTENT,
            "source": "server.chat.stream",
        }
    ]
    assert agent._model == "configured-model"
