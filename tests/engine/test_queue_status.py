"""The shared door's ``: queued <n>`` comments and ``queue_timeout`` frame."""

from __future__ import annotations

import json

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.engine._base import EngineConnectionError
from openjarvis.engine._stubs import QueueStatus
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
