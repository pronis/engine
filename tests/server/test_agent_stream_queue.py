"""The agent stream relays the shared door's queue positions as status frames."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.engine._stubs import queue_listener, token_listener  # noqa: E402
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
        listener(2)
        listener(0)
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
