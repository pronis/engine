"""A backend's display name for a model (``pronis_own.name`` on ``/v1/models``)
reaches the finish telemetry, so the footer shows the model behind ``local``."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from openjarvis.core.events import EventBus
from openjarvis.engine.multi import MultiEngine
from openjarvis.engine.openai_compat_engines import LemonadeEngine
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.server.models import ChatCompletionRequest  # noqa: E402
from openjarvis.server.routes import _handle_agent_stream  # noqa: E402

MODELS = "http://testhost:13305/v1/models"
NAME = "NVIDIA-Nemotron-3-Nano-4B-UD-Q4_K_XL"
ROWS = {
    "data": [
        {"id": "local", "pronis_own": {"name": NAME}},
        {"id": "plain"},
        {"id": "blank", "pronis_own": {"name": "  "}},
    ]
}


@respx.mock
def test_name_is_read_from_the_list_and_listed_once():
    listing = respx.get(MODELS).mock(return_value=httpx.Response(200, json=ROWS))
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        assert engine.model_name("local") == NAME
        assert engine.model_name("local") == NAME
        assert listing.call_count == 1
        assert engine.model_name("plain") is None
        assert engine.model_name("blank") is None
    finally:
        engine.close()


@respx.mock
def test_name_is_read_from_the_new_field_spelling():
    rows = {"data": [{"id": "local", "pronis_own": {"name": NAME}}]}
    respx.get(MODELS).mock(return_value=httpx.Response(200, json=rows))
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        assert engine.model_name("local") == NAME
    finally:
        engine.close()


@respx.mock
def test_a_model_missing_from_the_list_is_listed_again():
    # The box changed model since the first listing: the new id must be found.
    first = {"data": [{"id": "old", "pronis_own": {"name": "Old-Model"}}]}
    second = {"data": [{"id": "local", "pronis_own": {"name": NAME}}]}
    listing = respx.get(MODELS).mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=second)]
    )
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        assert engine.model_name("old") == "Old-Model"
        assert engine.model_name("local") == NAME
        assert listing.call_count == 2
    finally:
        engine.close()


@respx.mock
def test_name_passes_through_the_wrappers():
    respx.get(MODELS).mock(return_value=httpx.Response(200, json=ROWS))
    inner = LemonadeEngine(host="http://testhost:13305")
    try:
        multi = MultiEngine([("lemonade", inner)])
        wrapped = GuardrailsEngine(InstrumentedEngine(multi, EventBus()))
        assert wrapped.model_name("local") == NAME
        assert wrapped.model_name("nope") is None
    finally:
        inner.close()


class _Agent:
    _model = "m"

    def run(self, input_text, context=None):  # noqa: ARG002
        return AgentResult(content="Done.", tool_results=[], metadata={})


def _finish(engine) -> dict:
    request = ChatCompletionRequest(
        model="local", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _Agent(),
            "local",
            request,
            None,
            engine=engine,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    return next(
        json.loads(f[len("data: ") :])
        for f in asyncio.run(collect())
        if '"finish_reason": "stop"' in f
    )


def test_finish_telemetry_carries_the_name_when_the_backend_gives_one():
    engine = SimpleNamespace(engine_id="lmstudio", model_name=lambda m: NAME)
    assert _finish(engine)["telemetry"] == {"engine": "lmstudio", "model_name": NAME}


def test_finish_telemetry_is_unchanged_without_a_name():
    engine = SimpleNamespace(engine_id="lmstudio", model_name=lambda m: None)
    assert _finish(engine)["telemetry"] == {"engine": "lmstudio"}


# -- the model that answered THIS request (the door's alias switches boxes) ----

CHAT = "http://testhost:13305/v1/chat/completions"


def _backend(answers: list[str]):
    """Fake door: lists ``local`` as NAME; each chat is answered by the next model."""
    respx.get(MODELS).mock(return_value=httpx.Response(200, json=ROWS))
    queue = list(answers)

    def reply(request: httpx.Request) -> httpx.Response:
        who = queue.pop(0)
        if json.loads(request.content)["stream"]:
            frames = [
                {"model": who, "choices": [{"delta": {"content": "Hi"}}]},
                {"model": who, "choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
            body = "".join(f"data: {json.dumps(f)}\n\n" for f in frames)
            return httpx.Response(200, text=body + "data: [DONE]\n\n")
        body = {
            "model": who,
            "choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}],
        }
        return httpx.Response(200, json=body)

    respx.post(CHAT).mock(side_effect=reply)


class _GenAgent:
    _model = "local"

    def __init__(self, engine):
        self.engine = engine

    def run(self, input_text, context=None):  # noqa: ARG002
        from openjarvis.core.types import Message, Role

        out = self.engine.generate(
            [Message(role=Role.USER, content=input_text)], model="local"
        )
        return AgentResult(content=out["content"], tool_results=[], metadata={})


def _app_config():
    return SimpleNamespace(server=SimpleNamespace(stream_events=False))


def _direct_finish(engine) -> dict:
    from openjarvis.server.routes import _handle_stream

    request = ChatCompletionRequest(
        model="local", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_stream(
            engine, "local", request, None, app_config=_app_config()
        )
        return [f async for f in response.body_iterator]

    return next(
        json.loads(f[len("data: ") :])
        for f in asyncio.run(collect())
        if '"finish_reason": "stop"' in f and "telemetry" in f
    )


def _agent_finish(engine) -> dict:
    request = ChatCompletionRequest(
        model="local", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            _GenAgent(engine),
            "local",
            request,
            None,
            engine=engine,
            app_config=_app_config(),
        )
        return [f async for f in response.body_iterator]

    return next(
        json.loads(f[len("data: ") :])
        for f in asyncio.run(collect())
        if '"finish_reason": "stop"' in f and "telemetry" in f
    )


@pytest.mark.parametrize("finish", [_direct_finish, _agent_finish])
@respx.mock
def test_each_chat_names_the_model_that_answered_it(finish):
    _backend(["Qwen3.6-35B-A3B", "Gemma-3-4B", "local"])
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        names = [finish(engine)["telemetry"]["model_name"] for _ in range(3)]
    finally:
        engine.close()
    # a box model, the card's model, then a backend that echoes the alias
    assert names == ["Qwen3.6-35B-A3B", "Gemma-3-4B", NAME]
