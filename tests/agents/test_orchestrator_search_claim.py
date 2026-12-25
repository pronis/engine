"""A reply that says it found nothing has searched (friend report, 2026-12-24)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.events import EventBus
from openjarvis.core.types import ToolResult
from openjarvis.engine._stubs import token_listener
from openjarvis.tools._stubs import BaseTool, ToolSpec

CLAIM = "I couldn't find any credible reports of that."
ASK = "What happened at the summit yesterday?"


class _Search(BaseTool):
    tool_id = "web_search"

    def __init__(self) -> None:
        self.queries: list[str] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="web_search",
            description="Search the web.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        )

    def execute(self, **params) -> ToolResult:
        self.queries.append(params["query"])
        return ToolResult(
            tool_name="web_search", content="Summit: talks held.", success=True
        )


def _reply(content="", calls=None) -> dict:
    return {
        "content": content,
        "tool_calls": calls or [],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "model": "m",
        "finish_reason": "tool_calls" if calls else "stop",
    }


def _run(replies, tools=None, ask=ASK):
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = replies
    search = _Search()
    agent = OrchestratorAgent(engine, "m", tools=[search] if tools is None else tools)
    return agent.run(ask), search, engine


def test_a_claim_of_finding_nothing_runs_the_search_and_answers_again():
    result, search, engine = _run([_reply(CLAIM), _reply("The summit held talks.")])

    assert search.queries == [ASK]
    assert result.content == "The summit held talks."
    assert engine.generate.call_count == 2
    assert [r.tool_name for r in result.tool_results] == ["web_search"]
    # The second generation sees the claim's search result, not the claim.
    second = engine.generate.call_args_list[1].args[0]
    assert any(m.content == "Summit: talks held." for m in second)
    assert not any(m.content == CLAIM for m in second)


@pytest.mark.parametrize(
    "claim",
    [
        "No credible reports of this exist.",
        "From my search, nothing came up.",
        "Je n'ai trouvé aucun article à ce sujet.",
        "Aucune information fiable sur ce sujet.",
        "Ik kon geen betrouwbare bronnen vinden.",
        "Er zijn geen berichten over.",
    ],
)
def test_the_claim_is_read_in_english_french_and_dutch(claim):
    _, search, _ = _run([_reply(claim), _reply("Done.")])
    assert search.queries == [ASK]


def test_a_plain_answer_triggers_nothing():
    result, search, engine = _run([_reply("Paris is the capital of France.")])

    assert search.queries == []
    assert engine.generate.call_count == 1
    assert result.content == "Paris is the capital of France."


def test_a_second_claim_after_the_search_does_not_loop():
    result, search, engine = _run([_reply(CLAIM), _reply(CLAIM)])

    assert search.queries == [ASK]
    assert engine.generate.call_count == 2
    assert result.content == CLAIM


def test_a_claim_after_the_model_searched_itself_is_left_alone():
    call = {"id": "c1", "name": "web_search", "arguments": '{"query": "summit"}'}
    result, search, engine = _run(
        [_reply(calls=[call]), _reply(CLAIM)],
    )

    assert search.queries == ["summit"]
    assert result.content == CLAIM


def test_no_search_tool_offered_leaves_the_claim_alone():
    result, _, engine = _run([_reply(CLAIM)], tools=[])

    assert engine.generate.call_count == 1
    assert result.content == CLAIM


def test_a_claim_deep_in_a_long_answer_is_not_a_search_claim():
    long = "Here is a long essay. " * 30 + CLAIM
    result, search, _ = _run([_reply(long)])

    assert search.queries == []
    assert result.content == long


class _TokenEngine:
    """Streams its reply token by token, as a real engine does."""

    engine_id = "mock"

    def __init__(self, replies):
        self.replies = list(replies)

    def generate(self, messages, **kwargs):
        reply = self.replies.pop(0)
        on_token = token_listener.get()
        if on_token and reply["content"]:
            on_token(reply["content"])
        return reply


def test_the_streamed_chat_drops_the_claim_and_shows_the_search_then_the_answer():
    pytest.importorskip("fastapi")
    from openjarvis.server.models import ChatCompletionRequest
    from openjarvis.server.routes import _handle_agent_stream

    bus = EventBus()
    engine = _TokenEngine([_reply(CLAIM), _reply("The summit held talks.")])
    search = _Search()
    agent = OrchestratorAgent(engine, "m", tools=[search], bus=bus)
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": ASK}], stream=True
    )

    async def collect() -> list[str]:
        response = await _handle_agent_stream(
            agent, "m", request, None, bus=bus,
            app_config=SimpleNamespace(server=SimpleNamespace(stream_events=False)),
        )
        return [f async for f in response.body_iterator]

    frames = asyncio.run(collect())
    texts = [
        (i, json.loads(f[len("data: "):])["choices"][0]["delta"].get("content"))
        for i, f in enumerate(frames)
        if f.startswith("data: {")
    ]
    start = next(
        i for i, f in enumerate(frames) if f.startswith("event: tool_call_start")
    )
    # The claim went out before the tool row, which the app drops at that event;
    # everything after it is the answer.
    assert any(t == CLAIM and i < start for i, t in texts)
    assert "".join(t for i, t in texts if i > start and t) == "The summit held talks."
    assert search.queries == [ASK]
