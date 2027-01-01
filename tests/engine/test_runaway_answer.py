"""A model stuck repeating itself is stopped, and the person is told why."""

from __future__ import annotations

import json
import random

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.engine import _openai_compat as compat
from openjarvis.engine._stubs import token_listener
from openjarvis.engine.openai_compat_engines import VLLMEngine

# The shape of the reported answer: a handful of closing sentences in a loop.
FILLER = [
    "I'm here to provide useful information and support whenever possible.",
    "Let me know if you need anything else or want to explore a different topic.",
    "I'm happy to help with a wide range of inquiries that align with my guidelines.",
    "If you have any other questions, please feel free to ask.",
    "Thank you for your understanding.",
]
ASK = [Message(role=Role.USER, content="hi")]


def _loop(chars: int) -> str:
    return " ".join(FILLER * (chars // 300 + 1))[:chars]


def _prose(chars: int) -> str:
    rng = random.Random(1)
    words = [
        "".join(rng.choices("etaoinshrdlu", k=rng.randint(2, 9))) for _ in range(900)
    ]
    return " ".join(rng.choices(words, k=chars // 4))[:chars]


def _pieces(text: str) -> list[str]:
    return [text[i : i + 20] for i in range(0, len(text), 20)]


def _engine(text: str) -> VLLMEngine:
    lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": p}}]})
        for p in _pieces(text)
    ]
    lines += [
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}',
        "data: [DONE]",
    ]
    body = "\n\n".join(lines) + "\n\n"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=body))
    engine = VLLMEngine(host="http://testhost:8000")
    engine._client = httpx.Client(transport=transport, base_url="http://testhost:8000")
    engine._get_async_client = lambda: httpx.AsyncClient(
        transport=transport, base_url="http://testhost:8000"
    )
    return engine


def _generate(text: str) -> tuple[dict, str]:
    heard: list[str] = []
    token = token_listener.set(heard.append)
    try:
        return _engine(text).generate(ASK, model="m"), "".join(heard)
    finally:
        token_listener.reset(token)


def test_an_agents_answer_that_loops_is_stopped_and_says_so():
    result, heard = _generate(_prose(3000) + _loop(80_000))
    assert len(result["content"]) < 20_000
    assert result["content"].endswith(compat.RUNAWAY_NOTE)
    assert heard == result["content"]
    # "length" would have the agent ask it to go on.
    assert result["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_both_plain_streams_stop_too():
    text = _loop(80_000)
    said = "".join([t async for t in _engine(text).stream(ASK, model="m")])
    assert len(said) < 20_000 and said.endswith(compat.RUNAWAY_NOTE)
    chunks = [c async for c in _engine(text).stream_full(ASK, model="m")]
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].content == compat.RUNAWAY_NOTE and len(chunks) < 1000


@pytest.mark.parametrize(
    "text",
    [
        _prose(60_000),
        "\n".join(
            f"| {i} | item {i} | {i * 7 % 101} EUR | open |" for i in range(2000)
        ),
        "\n".join(
            f"def test_case_{i}():\n    assert add({i}, 1) == {i + 1}\n"
            for i in range(900)
        ),
        "I will not talk in class.\n" * 100,
    ],
    ids=["prose", "table", "code", "lines on request"],
)
def test_a_long_answer_that_goes_somewhere_is_left_alone(text):
    result, _ = _generate(text)
    assert result["content"] == text
    assert result["finish_reason"] == "length"
