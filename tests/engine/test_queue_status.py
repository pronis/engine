"""The shared door's ``: queued <n>`` comments and ``queue_timeout`` frame."""

from __future__ import annotations

import json

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.engine._base import EngineConnectionError
from openjarvis.engine._stubs import QueueStatus, queue_listener, token_listener
from openjarvis.engine.openai_compat_engines import VLLMEngine

MSGS = [Message(role=Role.USER, content="hi")]
CHUNK = 'data: {"choices":[{"delta":{"content":"Hi"}}]}'


def _engine(lines: list[str]) -> VLLMEngine:
    engine = VLLMEngine(host="http://localhost:8000")
    body = "\n".join(lines) + "\n"
    engine._async_transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text=body)
    )
    return engine


@pytest.mark.asyncio
async def test_stream_yields_queue_markers_in_order_then_content():
    engine = _engine([": queued 2", "", ": queued 0", "", CHUNK, "", "data: [DONE]"])
    out = [t async for t in engine.stream(MSGS, model="m")]
    assert [type(t) for t in out] == [QueueStatus, QueueStatus, str]
    assert [t.ahead for t in out[:2]] == [2, 0]
    assert "".join(out) == "Hi"


@pytest.mark.asyncio
async def test_stream_full_skips_queue_comments():
    engine = _engine([": queued 1", CHUNK, "data: [DONE]"])
    chunks = [c async for c in engine.stream_full(MSGS, model="m")]
    assert [c.content for c in chunks] == ["Hi"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["stream", "stream_full"])
async def test_queue_timeout_frame_is_an_error(method):
    err = {"message": "Too many people are waiting", "type": "queue_timeout"}
    frame = {"error": err}
    engine = _engine([": queued 3", f"data: {json.dumps(frame)}", "data: [DONE]"])
    with pytest.raises(EngineConnectionError, match="queue_timeout"):
        async for _ in getattr(engine, method)(MSGS, model="m"):
            pass


ANSWER = {
    "model": "m",
    "choices": [
        {
            "message": {
                "content": "Let me look.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "function": {
                            "name": "web_search",
                            "arguments": '{"query": "brussels"}',
                        },
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {"prompt_tokens": 50, "completion_tokens": 7},
}


def _sse(obj: dict) -> str:
    return "data: " + json.dumps(obj)


def _sync_engine(handler) -> VLLMEngine:
    engine = VLLMEngine(host="http://localhost:8000")
    engine._client = httpx.Client(
        base_url="http://localhost:8000", transport=httpx.MockTransport(handler)
    )
    return engine


def test_generate_with_listener_streams_and_matches_the_plain_result():
    seen: list[dict] = []
    frames = [
        ": queued 2",
        "",
        ": queued 1",
        "",
        _sse({"model": "m", "choices": [{"delta": {"content": "Let me "}}]}),
        _sse({"choices": [{"delta": {"content": "look."}}]}),
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "function": {"name": "web_", "arguments": ""},
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {
                                        "name": "search",
                                        "arguments": '{"query": ',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": '"brussels"}'}}
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            }
        ),
        _sse({"choices": [], "usage": ANSWER["usage"]}),
        "data: [DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body["stream"]:
            return httpx.Response(200, text="\n".join(frames) + "\n")
        return httpx.Response(200, json=ANSWER)

    engine = _sync_engine(handler)
    plain = engine.generate(MSGS, model="m")

    got: list[QueueStatus] = []
    token = queue_listener.set(got.append)
    try:
        streamed = engine.generate(MSGS, model="m")
    finally:
        queue_listener.reset(token)

    assert [g.ahead for g in got] == [2, 1]
    assert streamed == plain
    assert streamed["tool_calls"] == [
        {"id": "call_1", "name": "web_search", "arguments": '{"query": "brussels"}'}
    ]
    assert [b["stream"] for b in seen] == [False, True]
    assert seen[1]["stream_options"] == {"include_usage": True}


def test_generate_without_listener_posts_stream_false():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=ANSWER)

    _sync_engine(handler).generate(MSGS, model="m")
    assert seen[0]["stream"] is False
    assert "stream_options" not in seen[0]


def test_generate_with_listener_raises_on_queue_timeout_frame():
    frame = {"error": {"message": "Too many", "type": "queue_timeout"}}
    body = ": queued 3\n" + _sse(frame) + "\ndata: [DONE]\n"
    engine = _sync_engine(lambda request: httpx.Response(200, text=body))
    token = queue_listener.set(lambda ahead: None)
    try:
        with pytest.raises(EngineConnectionError, match="queue_timeout"):
            engine.generate(MSGS, model="m")
    finally:
        queue_listener.reset(token)


def test_generate_hands_each_content_delta_to_the_token_listener():
    frames = [
        _sse({"choices": [{"delta": {"content": "Hel"}}]}),
        _sse({"choices": [{"delta": {"content": "lo"}}]}),
        _sse({"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {}}),
        "data: [DONE]",
    ]
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="\n".join(frames) + "\n")

    got: list[str] = []
    token = token_listener.set(got.append)
    try:
        result = _sync_engine(handler).generate(MSGS, model="m")
    finally:
        token_listener.reset(token)
    assert got == ["Hel", "lo"]
    assert result["content"] == "Hello"
    assert seen[0]["stream"] is True


DETAIL = (
    ': queue-detail {"owner_requests": 2, "friend_answered": false, '
    '"friends_ahead": 1}'
)


@pytest.mark.asyncio
async def test_stream_carries_the_door_detail_on_the_queue_marker():
    engine = _engine([DETAIL, ": queued 3", "", ": queued 0", CHUNK, "data: [DONE]"])
    out = [t async for t in engine.stream(MSGS, model="m")]
    assert out[0].ahead == 3
    assert out[0].detail == {
        "owner_requests": 2,
        "friend_answered": False,
        "friends_ahead": 1,
    }
    assert out[1].detail == out[0].detail
    assert "".join(out) == "Hi"


@pytest.mark.asyncio
async def test_old_door_without_detail_gives_an_empty_detail():
    engine = _engine([": queued 1", CHUNK, "data: [DONE]"])
    out = [t async for t in engine.stream(MSGS, model="m")]
    assert out[0].detail == {}


@pytest.mark.asyncio
async def test_malformed_detail_is_ignored():
    engine = _engine([": queue-detail {oops", ": queued 1", CHUNK, "data: [DONE]"])
    out = [t async for t in engine.stream(MSGS, model="m")]
    assert out[0].ahead == 1 and out[0].detail == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["generate", "stream", "stream_full"])
@pytest.mark.parametrize("failure,code", [
    (httpx.ReadTimeout, "read_timeout"), (httpx.ConnectError, "unreachable"),
])
async def test_transport_failure_distinguishes_silence_from_connect(
    method, failure, code
):
    def fail(request):
        raise failure("no response", request=request)

    engine = _sync_engine(fail)
    engine._async_transport = httpx.MockTransport(fail)
    with pytest.raises(EngineConnectionError) as caught:
        if method == "generate":
            engine.generate(MSGS, model="m")
        else:
            async for _ in getattr(engine, method)(MSGS, model="m"):
                pass
    assert caught.value.code == code
    if code == "read_timeout":
        assert "timed out" in str(caught.value) and "reachable" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["generate", "stream", "stream_full"])
async def test_shared_read_timeout_after_queue_keeps_code_and_status(method):
    frame = _sse({"error": {"code": "read_timeout", "status": 504}})
    lines = [": queued 1", "", frame, "", "data: [DONE]"]
    engine = _engine(lines)
    engine._client = _sync_engine(
        lambda _: httpx.Response(200, text="\n".join(lines))
    )._client
    token = queue_listener.set(lambda _: None)
    try:
        with pytest.raises(EngineConnectionError) as caught:
            if method == "generate":
                engine.generate(MSGS, model="m")
            else:
                async for _ in getattr(engine, method)(MSGS, model="m"):
                    pass
    finally:
        queue_listener.reset(token)
    assert (caught.value.code, caught.value.status) == ("read_timeout", 504)


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["generate", "stream", "stream_full"])
@pytest.mark.parametrize("last", [": queued 1", CHUNK], ids=["queued", "partial"])
async def test_graceful_eof_is_not_a_completion(method, last):
    body = last + "\n\n" + _sse({"choices": [], "usage": {"total_tokens": 9}})

    def reply(_):
        return httpx.Response(200, text=body)

    engine = _sync_engine(reply)
    engine._async_transport = httpx.MockTransport(reply)
    token = token_listener.set(lambda _: None)
    try:
        with pytest.raises(EngineConnectionError) as caught:
            if method == "generate":
                engine.generate(MSGS, model="m")
            else:
                async for _ in getattr(engine, method)(MSGS, model="m"):
                    pass
    finally:
        token_listener.reset(token)
        engine.close()
    assert caught.value.code == "incomplete_response"


@pytest.mark.asyncio
async def test_finish_without_done_keeps_tool_only_reply_and_trailing_usage():
    calls = [{"index": 0, "id": "call1", "function": {"name": "f", "arguments": "{}"}}]
    lines = [
        _sse({"choices": [{"delta": {"tool_calls": calls}}]}),
        _sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        _sse({"choices": [], "usage": ANSWER["usage"]}),
    ]
    engine = _engine(lines)
    chunks = [c async for c in engine.stream_full(MSGS, model="m")]
    assert chunks[0].tool_calls == calls and chunks[1].finish_reason == "tool_calls"
    assert chunks[2].usage == ANSWER["usage"]
    assert not [t async for t in engine.stream(MSGS, model="m")]
    engine.close()

    engine = _sync_engine(lambda _: httpx.Response(200, text="\n".join(lines)))
    token = queue_listener.set(lambda _: None)
    try:
        result = engine.generate(MSGS, model="m")
    finally:
        queue_listener.reset(token)
        engine.close()
    assert result["finish_reason"] == "tool_calls"
    assert result["tool_calls"][0]["name"] == "f"
    assert result["usage"]["completion_tokens"] == 7
