"""Regression tests for streaming completed agent responses."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.core.events import EventBus  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.server.models import ChatCompletionRequest  # noqa: E402
from openjarvis.server.stream_bridge import AgentStreamBridge  # noqa: E402


def _streamed_content(events: list[str]) -> str:
    """Join assistant content from OpenAI-compatible data chunks."""
    content = []
    for event in events:
        if not event.startswith("data: {"):
            continue
        payload = json.loads(event.removeprefix("data: ").strip())
        choices = payload.get("choices")
        if choices and choices[0]["delta"].get("content"):
            content.append(choices[0]["delta"]["content"])
    return "".join(content)


def test_stream_replays_grounded_agent_result_without_second_inference():
    grounded_content = "My name is Jarvis. The tool reports 72 degrees."
    agent = MagicMock()
    agent._model = "configured-model"
    agent.run.return_value = AgentResult(
        content=grounded_content,
        tool_results=[
            ToolResult(tool_name="weather", content="72 degrees", success=True)
        ],
        metadata={"prompt_tokens": 10, "completion_tokens": 12, "total_tokens": 22},
    )

    async def ungrounded_replay(*args, **kwargs):
        raise AssertionError("stream_full must not run after agent.run")
        yield  # pragma: no cover

    agent._engine.stream_full = ungrounded_replay
    request = ChatCompletionRequest(
        model="requested-model",
        messages=[{"role": "user", "content": "Who are you, and what's outside?"}],
        stream=True,
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    async def collect_events() -> list[str]:
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect_events())

    assert _streamed_content(events) == grounded_content
    assert any(event.startswith("event: tool_results\n") for event in events)
    agent.run.assert_called_once()
    assert agent._model == "configured-model"


def test_pictures_reach_the_agents_messages_for_the_last_and_earlier_turns():
    from types import SimpleNamespace

    from openjarvis.agents._stubs import BaseAgent
    from openjarvis.core.types import Role

    first = "data:image/jpeg;base64,aGVsbG8="
    second = "data:image/png;base64,aGk="
    built: list = []
    agent = MagicMock()
    agent._model = "m"

    def run(input_text, context):
        fake = SimpleNamespace(_prompt_builder=None)
        built.extend(
            BaseAgent._build_messages(fake, input_text, context, system_prompt="s")
        )
        return AgentResult(content="ok")

    agent.run.side_effect = run
    agent._engine.stream_full = None
    request = ChatCompletionRequest(
        model="m",
        messages=[
            {"role": "user", "content": "what is this?", "images": [first]},
            {"role": "assistant", "content": "a receipt"},
            {"role": "user", "content": "and this one?", "images": [second]},
        ],
        stream=True,
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    async def drain() -> None:
        async for _ in bridge.stream():
            pass

    asyncio.run(drain())

    users = [m for m in built if m.role == Role.USER]
    assert [m.text for m in users] == ["what is this?", "and this one?"]
    assert [m.images for m in users] == [[first], [second]]


def test_a_request_with_too_many_pictures_is_refused():
    from pydantic import ValidationError

    from openjarvis.server.models import MAX_IMAGES

    too_many = ["data:,"] * (MAX_IMAGES + 1)
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="m",
            messages=[{"role": "user", "content": "x", "images": too_many}],
        )


def test_tool_call_start_serializes_arguments_for_sse_without_mutating_event():
    bridge = object.__new__(AgentStreamBridge)
    event_data = {
        "tool": "web_search",
        "arguments": {"query": "python"},
        "agent": "agent-1",
    }

    event = bridge._format_named_event("tool_call_start", event_data)
    payload = json.loads(event.split("data: ", 1)[1])

    assert payload["arguments"] == '{"query": "python"}'
    assert event_data["arguments"] == {"query": "python"}


def test_tool_call_start_preserves_already_serialized_arguments():
    bridge = object.__new__(AgentStreamBridge)

    event = bridge._format_named_event(
        "tool_call_start",
        {"tool": "web_search", "arguments": '{"query":"python"}'},
    )
    payload = json.loads(event.split("data: ", 1)[1])

    assert payload["arguments"] == '{"query":"python"}'


def test_an_upstream_refusal_reaches_the_app_with_its_code_before_the_text():
    """A Pronis door's 503 `owner_busy` used to arrive as answer text ("Sorry, an error
    occurred: ... returned HTTP 503: {...}"), so the app could only show it raw."""
    from openjarvis.engine._base import EngineConnectionError, error_code

    body = '{"error": {"message": "busy; retry shortly", "code": "owner_busy"}}'
    assert error_code(body) == "owner_busy"
    assert error_code("<html>502</html>") == "" and error_code('{"error": "x"}') == ""
    agent = MagicMock()
    agent._model = "configured-model"
    try:
        raise EngineConnectionError(
            "door returned HTTP 503", status=503, code=error_code(body)
        )
    except EngineConnectionError as refusal:
        wrapped = RuntimeError("agent failed")
        wrapped.__cause__ = refusal
    agent.run.side_effect = wrapped
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    async def collect_events() -> list[str]:
        return [event async for event in bridge.stream()]

    events = [e for e in asyncio.run(collect_events()) if e.startswith("data: {")]
    frames = [json.loads(e.removeprefix("data: ")) for e in events]
    errors = [n for n, f in enumerate(frames) if "error" in f]
    texts = [n for n, f in enumerate(frames) if "Sorry" in json.dumps(f.get("choices"))]
    assert errors and texts and errors[0] < texts[0], frames
    reason = frames[errors[0]]["error"]
    assert reason["code"] == "owner_busy" and reason["status"] == 503
    assert "Sorry, an error occurred" in _streamed_content(events)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["agent", "tools", "plain", "bridge"])
@pytest.mark.parametrize("status,code,expected", [
    (500, "", "http_error"), (None, "read_timeout", "read_timeout"),
    (503, "<private body>", "http_error"),
    # a door's own refusal codes reach the app, which words each one (chat-error.ts)
    (429, "daily_cap", "daily_cap"), (429, "rate_limited", "rate_limited"),
    (503, "box_busy", "box_busy"), (500, "Daily Cap!", "http_error"),
    (500, "a" * 41, "http_error"), (500, "4xx", "http_error"),
    (500, None, "http_error"),
])
async def test_stream_failure_before_legacy_text(
    monkeypatch, route, status, code, expected
):
    from openjarvis.engine._base import EngineConnectionError
    from openjarvis.server import routes

    failure = RuntimeError("wrapper: private body")
    failure.__cause__ = EngineConnectionError("private body", status=status, code=code)

    async def broken(*args, **kwargs):
        raise failure
        yield  # pragma: no cover

    request = ChatCompletionRequest.model_validate(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    )
    agent = MagicMock()
    agent.run.side_effect = failure
    engine = MagicMock(stream=broken, stream_full=broken)
    monkeypatch.setattr(routes, "_uses_direct_cloud_router", lambda *_: False)
    if route == "bridge":
        stream = AgentStreamBridge(agent, EventBus(), "m", request).stream()
    elif route == "agent":
        stream = (await routes._handle_agent_stream(agent, "m", request)).body_iterator
    else:
        handle = (
            routes._handle_stream_tools if route == "tools" else routes._handle_stream
        )
        stream = (await handle(engine, "m", request)).body_iterator

    events: list[str] = []
    async for frame in stream:
        assert isinstance(frame, str)
        events.append(frame)
    assert "private body" not in "".join(events)
    assert events[-1] == "data: [DONE]\n\n"
    frames = [json.loads(e.removeprefix("data: ")) for e in events[:-1]]
    assert [i for i, f in enumerate(frames) if "error" in f] == [1]
    reason = frames[1]["error"]
    assert (reason["code"], reason["status"]) == (expected, status)
    assert reason["message"] == _streamed_content(events)
    assert (str(status) if status else "timed out") in reason["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
async def test_partial_backend_eof_errors_before_legacy_stop(monkeypatch, tools):
    import httpx

    from openjarvis.engine.openai_compat_engines import OpenAICompatEngine
    from openjarvis.server import routes

    engine = OpenAICompatEngine(host="http://private.invalid")
    body = 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    engine._async_transport = httpx.MockTransport(
        lambda _: httpx.Response(200, text=body)
    )
    monkeypatch.setattr(engine, "model_name", lambda _: "m")
    monkeypatch.setattr(routes, "_uses_direct_cloud_router", lambda *_: False)
    request = ChatCompletionRequest.model_validate(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    )
    handle = routes._handle_stream_tools if tools else routes._handle_stream
    response = await handle(engine, "m", request)
    events: list[str] = []
    async for frame in response.body_iterator:
        assert isinstance(frame, str)
        events.append(frame)
    engine.close()
    assert events[-1] == "data: [DONE]\n\n"
    frames = [json.loads(e.removeprefix("data: ")) for e in events[:-1]]
    assert frames[1]["choices"][0]["delta"]["content"] == "partial"
    assert [i for i, f in enumerate(frames) if "error" in f] == [2]
    assert frames[2]["error"]["code"] == "incomplete_response"
    assert "private.invalid" not in "".join(events)
    assert len(frames) == 4 and frames[3]["choices"][0]["finish_reason"] == "stop"
