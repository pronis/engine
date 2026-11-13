"""The agent stream relays the shared door's queue positions as status frames."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.engine._stubs import (  # noqa: E402
    QueueStatus,
    queue_listener,
    token_listener,
)
from openjarvis.server.models import ChatCompletionRequest  # noqa: E402
from openjarvis.server.routes import (  # noqa: E402
    _handle_agent_stream,
    queue_message,
)


class _QueuedAgent:
    """Agent whose engine call reports queue positions, as generate() does."""

    _model = "configured-model"

    def run(self, input_text, context=None):  # noqa: ARG002
        listener = queue_listener.get()
        assert listener is not None
        listener(QueueStatus(2))
        listener(QueueStatus(0))
        return AgentResult(content="Done.", tool_results=[], metadata={})


def test_agent_stream_sends_status_frames_before_the_answer():
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _QueuedAgent(),
            "m",
            request,
            None,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    frames = asyncio.run(collect())
    status = [
        json.loads(f.split("data: ", 1)[1])["message"]
        for f in frames
        if f.startswith("event: status")
    ]
    assert status == [queue_message(2), queue_message(0)]
    last_status = max(i for i, f in enumerate(frames) if f.startswith("event: status"))
    answer = next(i for i, f in enumerate(frames) if '"content":"Done."' in f)
    assert last_status < answer
    assert queue_listener.get() is None


def test_agent_stream_finish_names_the_engine_that_answered():
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _QueuedAgent(),
            "m",
            request,
            None,
            engine=SimpleNamespace(engine_id="lmstudio"),
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    finish = next(
        json.loads(f[len("data: ") :])
        for f in asyncio.run(collect())
        if '"finish_reason": "stop"' in f
    )
    # Without it the desktop footer guessed "ollama" for every agent answer.
    assert finish["telemetry"] == {"engine": "lmstudio"}


class _TokenAgent:
    """Agent whose engine call hands tokens over as they arrive, as generate() does."""

    _model = "configured-model"

    def __init__(self, tokens, answer):
        self.tokens, self.answer = tokens, answer

    def run(self, input_text, context=None):  # noqa: ARG002
        on_token = token_listener.get()
        assert on_token is not None
        for t in self.tokens:
            on_token(t)
        return AgentResult(content=self.answer, tool_results=[], metadata={})


def _contents(agent) -> list[str]:
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            agent,
            "m",
            request,
            None,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    out = []
    for f in asyncio.run(collect()):
        if f.startswith("data: {"):
            delta = json.loads(f[len("data: ") :])["choices"][0]["delta"]
            if delta.get("content"):
                out.append(delta["content"])
    return out


def test_agent_stream_sends_each_token_as_its_own_frame():
    assert _contents(_TokenAgent(["Hel", "lo ", "there"], "Hello there")) == [
        "Hel",
        "lo ",
        "there",
    ]


def test_agent_stream_sends_the_whole_answer_when_no_token_streamed():
    assert _contents(_TokenAgent([], "Hello there")) == ["Hello there"]


def test_agent_stream_sends_the_tail_the_tokens_did_not_cover():
    assert _contents(_TokenAgent(["Hello"], "Hello there")) == ["Hello", " there"]


class _DrawingAgent:
    """Agent whose tool runs on a pool thread with the request's context, as the
    orchestrator runs it, while another request's tool publishes on the same bus."""

    _model = "configured-model"

    def __init__(self, bus):
        self.bus = bus

    def run(self, input_text, context=None):  # noqa: ARG002
        import contextvars
        import threading
        from concurrent.futures import ThreadPoolExecutor

        from openjarvis.core.events import EventType

        def tool():
            self.bus.publish(
                EventType.TOOL_CALL_START,
                {"tool": "image_generate", "arguments": {"prompt": "a cat"}},
            )
            self.bus.publish(
                EventType.TOOL_CALL_PROGRESS,
                {"tool": "image_generate", "text": "Drawing the cat"},
            )
            self.bus.publish(
                EventType.TOOL_CALL_END,
                {
                    "tool": "image_generate",
                    "success": True,
                    "result": "shown",
                    "metadata": {"image": "a" * 32 + ".png"},
                },
            )

        with ThreadPoolExecutor(1) as pool:
            pool.submit(contextvars.copy_context().run, tool).result()
        other = threading.Thread(
            target=self.bus.publish,
            args=(EventType.TOOL_CALL_END, {"tool": "shell_exec", "success": True}),
        )
        other.start()
        other.join()
        return AgentResult(content="Here it is.", tool_results=[], metadata={})


def test_agent_stream_sends_this_turns_tool_events():
    from openjarvis.core.events import EventBus

    bus = EventBus()
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "draw"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _DrawingAgent(bus),
            "m",
            request,
            None,
            bus=bus,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    frames = asyncio.run(collect())
    events = [
        (f.split("\n", 1)[0][len("event: ") :], json.loads(f.split("data: ", 1)[1]))
        for f in frames
        if f.startswith("event: tool_call")
    ]
    # The app shows the picture from the end event's name; another request's tool
    # on the same bus never reaches this chat.
    assert events == [
        (
            "tool_call_start",
            {"tool": "image_generate", "arguments": '{"prompt": "a cat"}'},
        ),
        # A tool that streams its steps (a research run) shows each one as it happens.
        ("tool_call_progress", {"tool": "image_generate", "text": "Drawing the cat"}),
        (
            "tool_call_end",
            {
                "tool": "image_generate",
                "success": True,
                "result": "shown",
                "metadata": {"image": "a" * 32 + ".png"},
            },
        ),
    ]
    answer = next(i for i, f in enumerate(frames) if "Here it is." in f)
    end = next(i for i, f in enumerate(frames) if f.startswith("event: tool_call_end"))
    assert end < answer


class _ContextAgent:
    _model = "configured-model"

    def __init__(self):
        self.metadata = None

    def run(self, input_text, context=None):  # noqa: ARG002
        self.metadata = dict(context.metadata)
        return AgentResult(content="ok", tool_results=[], metadata={})


@pytest.mark.parametrize("stream_events", [False, True])
def test_the_tool_the_app_asks_for_reaches_the_agent(stream_events):
    from openjarvis.core.events import EventBus

    agent = _ContextAgent()
    agent._engine = SimpleNamespace(stream_full=None)
    request = ChatCompletionRequest(
        model="m",
        messages=[{"role": "user", "content": "a cat"}],
        stream=True,
        use_tool="image_generate",
    )

    async def collect() -> None:
        response = await _handle_agent_stream(
            agent,
            "m",
            request,
            None,
            bus=EventBus(),
            app_config=SimpleNamespace(
                server=SimpleNamespace(stream_events=stream_events)
            ),
        )
        async for _ in response.body_iterator:
            pass

    asyncio.run(collect())
    assert agent.metadata["use_tool"] == "image_generate"


class _NarratingAgent:
    """Writes a line before its tool call, then streams only part of its answer."""

    _model = "configured-model"

    def __init__(self, bus):
        self.bus = bus

    def run(self, input_text, context=None):  # noqa: ARG002
        from openjarvis.core.events import EventType

        on_token = token_listener.get()
        on_token("Let me search.")
        bus = self.bus
        bus.publish(EventType.TOOL_CALL_START, {"tool": "web_search", "arguments": {}})
        bus.publish(EventType.TOOL_CALL_END, {"tool": "web_search", "success": True})
        on_token("Ruff")
        return AgentResult(content="Ruff replaced both.", tool_results=[], metadata={})


def test_a_tool_call_starts_the_answer_over_so_its_tail_still_arrives():
    """The narration before a tool call is not the answer (objective 4, 2026-11-12):
    the app drops it at tool_call_start; the tail is cut against this turn's text."""
    from openjarvis.core.events import EventBus

    bus = EventBus()
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "q"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _NarratingAgent(bus), "m", request, None, bus=bus,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    frames = asyncio.run(collect())
    start = next(
        i for i, f in enumerate(frames) if f.startswith("event: tool_call_start")
    )
    after = [
        json.loads(f[len("data: ") :])["choices"][0]["delta"].get("content")
        for f in frames[start:]
        if f.startswith("data: {")
    ]
    assert "".join(c for c in after if c) == "Ruff replaced both."
