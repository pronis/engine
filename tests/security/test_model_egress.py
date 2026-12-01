"""A conversation holding the owner's private material asks before it leaves.

Security review G4 (2026-12-01): a turn that read the owner's notes or messages
sent them, whole, to a friend's model or a cloud model, with no warning. The
engine now names the turn's private labels to hai-context, which refuses to
send such a conversation off his computers; the engine asks him on a card, and
only his yes repeats the call.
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
from openjarvis.security import approval_gate, model_egress
from openjarvis.security.taint import TaintLabel, TaintSet
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

FRIEND = "shared/ola/model-a"
ANSWER = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
REFUSAL = {"error": {"message": "private", "type": "invalid_request_error",
                     "code": "private_context"}}
MESSAGES = [Message(role=Role.USER, content="hi")]


class _Context:
    """hai-context: refuses a private conversation without the owner's yes."""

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
async def test_a_streamed_turn_the_owner_refuses_streams_nothing() -> None:
    context = _Context()
    executor, _ = _executor(False)
    model_egress.bind(executor)
    with pytest.raises(EngineConnectionError):
        [c async for c in _engine(context).stream_full(MESSAGES, model=FRIEND)]
    assert len(context.seen) == 1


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
    queued: List[str] = []

    class Store:
        bus = None

        def get_permission(self, key):
            return None

        def queue_action(self, **kwargs):
            queued.append(kwargs["permission_key"])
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
        assert model_egress.approve(FRIEND) is False  # nobody answered: denied
    assert queued == ["tool_call:send_to_model#taint"]
