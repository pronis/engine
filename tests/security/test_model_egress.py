"""A conversation holding the owner's private material asks before it leaves.

The engine names the turn's private labels to context, which refuses to
send such a conversation off the owner's computers; the engine asks on a card,
and only a yes repeats the call.
"""

from __future__ import annotations

import json
from typing import Any, List

import httpx
import pytest

from openjarvis.core.config import ApprovalPolicyConfig
from openjarvis.core.types import Message, Role, ToolCall, ToolResult
from openjarvis.engine._base import EngineConnectionError
from openjarvis.engine.openai_compat_engines import VLLMEngine
from openjarvis.security import approval_gate, model_egress, taint
from openjarvis.security.taint import TaintLabel, TaintSet
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

FRIEND = "shared/ola/model-a"
ANSWER = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
REFUSAL = {"error": {"message": "private", "type": "invalid_request_error",
                     "code": "private_context"}}
MESSAGES = [Message(role=Role.USER, content="hi")]


class _Context:
    """context: refuses a private conversation without the owner's yes."""

    def __init__(self) -> None:
        self.seen: List[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(dict(request.headers))
        private = request.headers.get("x-pronis-taint")
        if private and request.headers.get("x-pronis-private-ok") != "1":
            return httpx.Response(403, json=REFUSAL)
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, text='data: {"choices":[{"delta":'
                                  '{"content":"ok"}}]}\n\ndata: [DONE]\n')
        return httpx.Response(200, json=ANSWER)


def _engine(context: _Context) -> VLLMEngine:
    engine = VLLMEngine(host="http://ctx")
    engine._client = httpx.Client(base_url="http://ctx",
                                  transport=httpx.MockTransport(context))
    engine._async_transport = httpx.MockTransport(context)
    return engine


def _executor(answer: bool, labels=(TaintLabel.USER_PRIVATE,)):
    asked: List[str] = []

    def confirm(prompt: str) -> bool:
        asked.append(prompt)
        return answer

    executor = ToolExecutor([], confirm_callback=confirm, taint_tracking=True)
    executor.add_taint(TaintSet.from_labels(*labels))
    return executor, asked


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["generate", "stream_full", "stream"])
async def test_review_is_of_the_pending_input_not_the_turn_flags(lane) -> None:
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    email = "synthetic@example.invalid"
    messages = [
        Message(Role.SYSTEM, "instructions"),
        Message(Role.USER, email, name="hidden", images=["aGlkZGVu"]),
        Message(Role.ASSISTANT, None, tool_calls=[
            ToolCall("hidden-id", "vault_read", '{"path":"hidden"}'),
        ]),
        Message(Role.TOOL, "a note", name="vault_read", tool_call_id="hidden-id"),
        Message(Role.TOOL, "password=hidden123", name="hidden_tool"),
    ]
    with model_egress.turn(executor):
        if lane == "stream":
            assert [c async for c in engine.stream(messages, model=FRIEND)] == ["ok"]
        elif lane == "stream_full":
            [c async for c in engine.stream_full(messages, model=FRIEND)]
        else:
            engine.generate(messages, model=FRIEND)
    prompt, = asked
    assert prompt.endswith("[taint: user_private]")
    assert all(word not in prompt for word in (
        "instructions", email, "hidden", "aGlkZGVu", "a note", "password=",
    ))
    args = json.loads(prompt.split(" with args ")[1].split("? [taint:")[0])
    assert args["model"] == FRIEND
    assert "outside your devices" in args["warning"]
    assert "rest of this turn" in args["warning"]
    review = args["review"]
    assert review["total"] == 5
    system, user, assistant, note, other = review["messages"]
    assert system == {"position": 1, "role": "system", "chars": 12}
    assert user == {"position": 2, "role": "user", "chars": len(email),
                    "images": 1, "matches": {"email": 1}}
    assert assistant["calls"] == 1 and assistant["chars"] == len('{"path":"hidden"}')
    assert note == {"position": 4, "role": "tool", "chars": 6, "source": "vault_read"}
    assert other["matches"] == {"secret": 1} and "source" not in other
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"]


@pytest.mark.parametrize("model", [
    "model?key=hidden", "sk-" + "X" * 32, "shared/../path", "hf_" + "X" * 32,
    "shared/github_pat_" + "X" * 24, "owner/model:token:hidden",
])
def test_review_bounds_untrusted_data_without_changing_the_request(model) -> None:
    context = _Context()
    executor, asked = _executor(False, (TaintLabel.SECRET,))
    messages = [Message(Role.USER, "old") for _ in range(100)]
    messages.append(Message(Role.USER, "x" * 50000))
    with model_egress.turn(executor), pytest.raises(EngineConnectionError):
        _engine(context).generate(messages, model=model, tools=[{"name": "hidden"}])
    prompt, = asked
    assert model not in prompt and "hidden" not in prompt
    args = json.loads(prompt.split(" with args ")[1].split("? [taint:")[0])
    assert args["model"] is None
    review = args["review"]
    assert review["tools"] == 1 and review["total"] == 101
    assert len(review["messages"]) < 101
    assert review["messages"][-1] == {
        "position": 101, "role": "user", "chars": 50000, "partial": True,
    }
    assert len(context.seen) == 1


@pytest.mark.parametrize("model", [
    "bearer:syntheticsecret", "secret:syntheticsecret", "apiKey:syntheticsecret",
    "shared/000-00-0000", "202.555.0100", "0000-0000-0000-0000", "0000000000000000",
    "shared/example/Qwen4-35B-A3B-Uncensored",
])
def test_destination_redaction_is_independent_of_turn_detector(monkeypatch, model):
    monkeypatch.setattr(taint, "_generic_patterns", False)
    executor, asked = _executor(False)
    with model_egress.turn(executor):
        assert not model_egress.approve(model)
    prompt, = asked
    if model == "shared/example/Qwen4-35B-A3B-Uncensored":
        assert model in prompt
    else:
        assert model not in prompt


def test_a_private_turn_is_sent_only_after_the_owners_yes() -> None:
    context = _Context()
    executor, asked = _executor(True)
    with model_egress.turn(executor):
        result = _engine(context).generate(MESSAGES, model=FRIEND)
    assert result["content"] == "ok"
    assert len(asked) == 1
    assert asked[0].startswith("Allow execution of tool 'send_to_model'")
    assert asked[0].endswith("[taint: user_private]") and FRIEND in asked[0]
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"]


def test_the_owners_no_stops_it_and_nothing_is_sent_again() -> None:
    context = _Context()
    executor, asked = _executor(False)
    with model_egress.turn(executor), pytest.raises(EngineConnectionError):
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert len(asked) == 1 and len(context.seen) == 1


def test_one_yes_covers_the_rest_of_the_turn() -> None:
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=FRIEND)
        engine.generate(MESSAGES, model=FRIEND)
    assert len(asked) == 1
    assert context.seen[-1].get("x-pronis-private-ok") == "1"


def test_approval_is_specific_to_one_model_and_turn() -> None:
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=FRIEND)
        engine.generate(MESSAGES, model="shared/ola/task-model")
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=FRIEND)
    assert len(asked) == 3
    assert "shared/ola/task-model" in asked[1]
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"] * 3


@pytest.mark.parametrize("labels", [(), (TaintLabel.EXTERNAL, TaintLabel.CHAT)])
def test_a_turn_with_nothing_private_says_nothing_and_asks_nothing(labels) -> None:
    context = _Context()
    executor, asked = _executor(True, labels)
    with model_egress.turn(executor):
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert asked == [] and "x-pronis-taint" not in context.seen[0]


@pytest.mark.asyncio
async def test_the_streamed_turn_asks_the_same_way() -> None:
    context = _Context()
    executor, asked = _executor(True)
    model_egress.bind(executor)
    chunks = [c async for c in _engine(context).stream_full(MESSAGES, model=FRIEND)]
    assert any(c.content == "ok" for c in chunks)
    assert len(asked) == 1
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["stream_full", "stream"])
async def test_a_streamed_turn_the_owner_refuses_streams_nothing(lane) -> None:
    context = _Context()
    executor, asked = _executor(False)
    model_egress.bind(executor)
    stream = getattr(_engine(context), lane)
    with pytest.raises(EngineConnectionError):
        async for _ in stream(MESSAGES, model=FRIEND):
            pytest.fail("a denied call must not yield a chunk")
    assert len(asked) == 1 and len(context.seen) == 1


@pytest.mark.asyncio
async def test_unflagged_plain_stream_needs_no_consent() -> None:
    context = _Context()
    executor, asked = _executor(False, ())
    with model_egress.turn(executor):
        chunks = [c async for c in _engine(context).stream(MESSAGES, model=FRIEND)]
    assert chunks == ["ok"] and not asked
    headers, = context.seen
    assert "x-pronis-taint" not in headers and "x-pronis-private-ok" not in headers


class _Vault(BaseTool):
    tool_id = "vault_read"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="vault_read", description="v", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="vault_read", content="a plain note", success=True)


def test_reading_the_owners_notes_marks_the_turn_private() -> None:
    executor = ToolExecutor([_Vault()], taint_tracking=True)
    executor.execute(ToolCall(id="1", name="vault_read", arguments="{}"))
    assert TaintLabel.USER_PRIVATE in executor.taint.labels


def test_the_card_reaches_the_owner_through_the_chat_gate() -> None:
    """The chat route's gate asks only for ALWAYS_ASK tools; this ask still reaches
    the queue as a taint ask, and no bar or remembered rule answers it."""
    queued: List[dict] = []

    class Store:
        bus = None

        def get_permission(self, key):
            return None

        def queue_action(self, **kwargs):
            queued.append(kwargs)
            return type("A", (), {"id": "a"})()

        def get_action(self, action_id):
            return None

        def update_status(self, *args):
            pass

    gate = approval_gate.ApprovalGate(
        store=Store(), timeout=0.0, context="interactive", only=frozenset(),
        taint_asks=True, policy=ApprovalPolicyConfig(enabled=True, interactive="write"),
    )
    executor = ToolExecutor([], confirm_callback=gate.confirm, taint_tracking=True)
    executor.add_taint(TaintSet.from_labels(TaintLabel.USER_PRIVATE))
    with model_egress.turn(executor):
        with pytest.raises(EngineConnectionError):
            _engine(_Context()).generate(MESSAGES, model=FRIEND)
    action, = queued
    assert action["permission_key"] == "tool_call:send_to_model#taint"
    assert action["payload"]["taint"] == "user_private"
    args = json.loads(action["payload"]["arguments"])
    assert args["review"]["messages"] == [{"position": 1, "role": "user", "chars": 2}]
    assert "outside your devices" in action["description"]
