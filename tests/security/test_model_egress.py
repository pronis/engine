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

from openjarvis.agents._stubs import AgentResult, ToolUsingAgent
from openjarvis.core.config import ApprovalPolicyConfig, SecurityConfig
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


def _owner_security() -> SecurityConfig:
    return SecurityConfig(
        enforce_tool_confirmation=True, always_ask_approvers=["cockpit"],
    )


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


class _TwoRounds(ToolUsingAgent):
    agent_id = "consent_test"

    def run(self, input, context=None, **kwargs):
        self._executor.add_taint(TaintSet.from_labels(TaintLabel.USER_PRIVATE))
        messages = [Message(Role.USER, input)]
        self._generate(messages)
        result = self._generate(messages)
        return AgentResult(content=result["content"], turns=2)


def test_nested_direct_system_ask_keeps_private_labels_without_parent_grant():
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.system import JarvisSystem

    context = _Context()
    engine = _engine(context)
    system = JarvisSystem(JarvisConfig(), EventBus(), engine, "vllm", FRIEND)
    outer, asked = _executor(True)
    with model_egress.turn(outer, fresh=True):
        assert engine.generate(MESSAGES, model=FRIEND)["content"] == "ok"
        with pytest.raises(EngineConnectionError) as err:
            system.ask("synthetic nested query", context=False)
        assert err.value.code == "model_consent_unavailable"
        assert engine.generate(MESSAGES, model=FRIEND)["content"] == "ok"
    assert len(asked) == 1
    assert [
        (h.get(model_egress.TAINT_HEADER), h.get(model_egress.PRIVATE_OK_HEADER))
        for h in context.seen
    ] == [
        ("user_private", None), ("user_private", "1"),
        ("user_private", None), ("user_private", "1"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["fresh", "executor_switch", "stream"])
async def test_nested_scopes_union_labels_without_sharing_grants(entrypoint):
    outer, _ = _executor(True)
    inner, _ = _executor(True, (TaintLabel.PII,))
    expected = {model_egress.TAINT_HEADER: "pii,user_private"}

    async def frames():
        assert model_egress.headers(FRIEND) == expected
        yield "ok"

    with model_egress.turn(outer, fresh=True):
        assert model_egress.approve(FRIEND)
        if entrypoint == "stream":
            stream = model_egress.scoped_stream(inner, frames())
            assert [f async for f in stream] == ["ok"]
        else:
            with model_egress.turn(inner, fresh=entrypoint == "fresh"):
                assert model_egress.headers(FRIEND) == expected
        assert model_egress.headers(FRIEND) == {
            model_egress.TAINT_HEADER: "user_private",
            model_egress.PRIVATE_OK_HEADER: "1",
        }


def test_tick_reuses_consent_across_model_calls_but_not_across_ticks(
    tmp_path, monkeypatch,
):
    from types import SimpleNamespace

    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.agents.manager import AgentManager
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.core.registry import AgentRegistry

    context = _Context()
    system = SimpleNamespace(
        engine=_engine(context), model=FRIEND, config=JarvisConfig(),
    )
    manager = AgentManager(db_path=str(tmp_path / "agents.db"))
    AgentRegistry.register_value(_TwoRounds.agent_id, _TwoRounds)
    agent = manager.create_agent(
        name="test", agent_type=_TwoRounds.agent_id,
        config={"model": FRIEND, "mcp_tools": False},
    )
    tick = AgentExecutor(manager=manager, event_bus=EventBus())
    tick.set_system(system)
    approvals = []

    def confirm(prompt):
        approvals.append(prompt)
        return True

    monkeypatch.setattr(tick, "_confirm_callback", confirm, raising=False)
    try:
        tick.execute_tick(agent["id"])
        tick.execute_tick(agent["id"])
        record = manager.get_agent(agent["id"])
        assert record is not None and record["status"] == "idle"
    finally:
        manager.close()
    assert len(approvals) == 2
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1",
    ]


def test_tick_does_not_retry_when_no_approver_is_configured(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from openjarvis.agents import executor as runner
    from openjarvis.agents.manager import AgentManager
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus, EventType
    from openjarvis.core.registry import AgentRegistry

    config = JarvisConfig()
    config.security.enforce_tool_confirmation = True
    context = _Context()
    system = SimpleNamespace(engine=_engine(context), model=FRIEND, config=config)
    AgentRegistry.register_value(_TwoRounds.agent_id, _TwoRounds)
    monkeypatch.setattr(runner, "retry_delay", lambda _: 0)
    bus = EventBus()
    errors = []
    bus.subscribe(EventType.AGENT_TICK_ERROR, lambda e: errors.append(e.data))
    manager = AgentManager(db_path=str(tmp_path / "agents.db"))
    try:
        agent = manager.create_agent(
            name="test", agent_type=_TwoRounds.agent_id,
            config={"model": FRIEND, "mcp_tools": False},
        )
        tick = runner.AgentExecutor(manager=manager, event_bus=bus)
        tick.set_system(system)
        tick.execute_tick(agent["id"])
    finally:
        manager.close()
    assert len(context.seen) == 1
    error, = errors
    assert error["code"] == "model_consent_no_approver"


def test_channel_message_is_fresh_even_when_called_inside_an_approved_run():
    from unittest.mock import Mock

    from openjarvis.agents.channel_agent import ChannelAgent
    from openjarvis.channels._stubs import ChannelMessage

    context = _Context()
    executor, asked = _executor(True)
    agent = _TwoRounds(_engine(context), FRIEND)
    agent._executor = executor
    channel = Mock()
    bridge = ChannelAgent(channel, agent)
    msg = ChannelMessage(channel="test", sender="synthetic", content="hello")
    try:
        with model_egress.turn(executor):
            agent.run("outer")
            bridge._process_message(msg)
            agent.run("outer again")
    finally:
        bridge.shutdown()
    assert len(asked) == 2
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1", "1", "1",
    ]
    assert channel.send.call_args.args[1] == "ok"


def test_concurrent_channel_message_cannot_reset_another_runs_taint():
    import threading
    from unittest.mock import Mock

    from openjarvis.agents.channel_agent import ChannelAgent
    from openjarvis.channels._stubs import ChannelMessage

    context = _Context()
    executor, asked = _executor(True)
    private_entered, other_entered, release = (threading.Event() for _ in range(3))

    class Agent(_TwoRounds):
        def run(self, input, context=None, **kwargs):
            if "@" in input:
                private_entered.set()
                assert release.wait(2)
                result = self._generate([Message(Role.USER, input)])
                return AgentResult(content=result["content"])
            other_entered.set()
            return AgentResult(content="ok")

    agent = Agent(_engine(context), FRIEND)
    agent._executor = executor
    channel = Mock()
    bridge = ChannelAgent(channel, agent, taint_tracking=True)
    callback = channel.on_message.call_args.args[0]
    try:
        callback(ChannelMessage(
            channel="test", sender="private", content="one@example.invalid",
        ))
        assert private_entered.wait(1)
        callback(ChannelMessage(channel="test", sender="other", content="hello"))
        other_entered.wait(0.1)
    finally:
        release.set()
        bridge.shutdown()
    assert other_entered.is_set()
    assert len(asked) == 1
    assert [h.get(model_egress.TAINT_HEADER) for h in context.seen] == ["pii", "pii"]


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
    assert args["model"] is None and FRIEND not in prompt
    assert "outside your devices" in args["warning"]
    assert args["scope"] == "request" and args["has_images"] is True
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


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["generate", "stream_full", "stream"])
@pytest.mark.parametrize("part_type", ["image_url", "input_image"])
@pytest.mark.parametrize("history", [0, 41])
async def test_pictures_never_reuse_or_create_grants(
    monkeypatch, lane, part_type, history,
):
    from openjarvis.engine import _openai_compat as compat

    serialize = compat.messages_to_dicts

    def wire_messages(messages):
        wire = serialize(messages)
        if isinstance(wire[0]["content"], list):
            wire[0]["content"][1] = {"type": part_type, "image_url": "hidden-image"}
        return wire

    monkeypatch.setattr(compat, "messages_to_dicts", wire_messages)
    pictured = [Message(Role.USER, "picture", images=["aGlkZGVu"])] + MESSAGES * history
    context = _Context()
    executor, asked = _executor(True)
    send = getattr(_engine(context), lane)
    with model_egress.turn(executor):
        for messages in [pictured, pictured, MESSAGES, MESSAGES, pictured, MESSAGES]:
            if lane == "generate":
                send(messages, model=FRIEND)
            else:
                async for _ in send(messages, model=FRIEND):
                    pass

    sent = [headers.get(model_egress.PRIVATE_OK_HEADER) for headers in context.seen]
    assert sent == [None, "1", None, "1", None, "1", "1", None, "1", "1"]
    assert len(asked) == 4
    for i, prompt in enumerate(asked):
        args = json.loads(prompt.split(" with args ")[1].split("? [taint:")[0])
        assert "hidden-image" not in prompt
        if i == 2:
            assert args["model"] == FRIEND and args["scope"] == "turn"
            assert args["has_images"] is False
        else:
            assert args["model"] is None and args["scope"] == "request"
            assert args["has_images"] is True
            visible = args["review"]["messages"][0].get("images", 0)
            assert visible == (0 if history else 1)


def test_review_names_diagnostics_via_their_call_ids_without_leaking_details() -> None:
    context = _Context()
    executor, asked = _executor(False, (TaintLabel.SECRET,))
    messages = [
        Message(Role.USER, "synthetic request"),
        Message(Role.ASSISTANT, None, tool_calls=[
            ToolCall("hidden-id-1", "setup_log", '{"path":"synthetic/file"}'),
            ToolCall("hidden-id-2", "system_status", '{}'),
            ToolCall("hidden-id-3", "unreviewed_name", '{}'),
        ]),
        Message(Role.TOOL, "token=synthetic12345678", tool_call_id="hidden-id-1"),
        Message(Role.TOOL, "synthetic@example.invalid", tool_call_id="hidden-id-2"),
        Message(Role.TOOL, "address 192.0.2.1", tool_call_id="hidden-id-3"),
    ]
    with model_egress.turn(executor), pytest.raises(EngineConnectionError):
        _engine(context).generate(messages, model=FRIEND)
    prompt, = asked
    assert prompt.endswith("[taint: secret]")
    assert all(value not in prompt for value in (
        "hidden-id", "synthetic", "unreviewed_name", "192.0.2.1", "path",
    ))
    args = json.loads(prompt.split(" with args ")[1].split("? [taint:")[0])
    setup, status, other = args["review"]["messages"][2:]
    assert setup["source"] == "setup_log" and setup["matches"] == {"secret": 1}
    assert status["source"] == "system_status" and status["matches"] == {"email": 1}
    assert "source" not in other
    assert {"setup_log", "system_status"}.isdisjoint(taint.PRIVATE_OUTPUT_TOOLS)


@pytest.mark.parametrize("malformed", [
    {}, {"arguments": None}, {"arguments": {"synthetic": "not shown"}}, None,
])
def test_pending_review_keeps_call_count_when_arguments_are_malformed(
    monkeypatch, malformed,
):
    from openjarvis.engine import _openai_compat as compat

    executor, asked = _executor(False)
    messages = [Message(Role.ASSISTANT, None, tool_calls=[
        ToolCall("synthetic-id", "setup_log", "unused"),
        ToolCall("another-id", "setup_log", "synthetic@example.invalid"),
    ])]
    serialize = compat.messages_to_dicts

    def wire(msgs):
        data = serialize(msgs)
        call = data[0]["tool_calls"][0]
        if malformed is None:
            call["function"] = None
        else:
            del call["function"]["arguments"]
            call["function"].update(malformed)
        return data

    monkeypatch.setattr(compat, "messages_to_dicts", wire)
    context = _Context()
    with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
        _engine(context).generate(messages, model=FRIEND)
    assert err.value.code == "model_consent_denied"
    assert len(context.seen) == 1
    prompt, = asked
    assert "synthetic" not in prompt
    args = json.loads(prompt.split(" with args ")[1].split("? [taint:")[0])
    assert args["review"]["messages"] == [{
        "position": 1, "role": "assistant", "calls": 2,
        "chars": len("synthetic@example.invalid"), "matches": {"email": 1},
    }]


@pytest.mark.parametrize("model", [
    "model?key=hidden", "sk-" + "X" * 32, "shared/../path", "hf_" + "X" * 32,
    "shared/github_pat_" + "X" * 24, "owner/model:token:hidden",
    "C:/Users/hidden", "home/hidden/config", "shared/192.0.2.1/model",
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
    "shared/demo-tiiny/Qwen4-35B-A3B-Uncensored",
])
def test_destination_redaction_is_independent_of_turn_detector(monkeypatch, model):
    monkeypatch.setattr(taint, "_generic_patterns", False)
    executor, asked = _executor(False)
    with model_egress.turn(executor):
        assert not model_egress.approve(model)
    prompt, = asked
    if model == "shared/demo-tiiny/Qwen4-35B-A3B-Uncensored":
        assert model in prompt
    else:
        assert model not in prompt


@pytest.mark.parametrize("model", [
    "private-workstation.local", "shared/private-workstation.local/model-a",
    "vendor/private-host.local", "shared/demo-host/private-host.local",
    "shared/demo-host/org/private-host.local", "shared/demo-host//model-a",
    "/home/hidden/model-a.gguf", "vendor/nested/model-a", "Vendor/model-a",
    "openrouter/auto", "box/model-a", "shared/model-a", "vendor/any",
    "shared/demo-host/openrouter/auto", "shared/demo-host/auto",
    "shared/demo-host/a/b/c/d/e", "vendor/model-a.gguf", "v" * 33 + "/model-a",
    "shared/-box/model-a", "vendor/host.Quebec",
    "shared/demo-host/org/any", "vendor/sk-" + "X" * 24, "vendor/" + "x" * 65,
    "shared/demo-host/AKIA" + "0" * 16,
    "shared/akia" + "0" * 16 + "/model-a",
    "shared/demo-host/xoxb-" + "0" * 16,
    "shared/demo-host/any:latest", "shared/demo-host/any-shared:latest",
    f"{FRIEND}:private-host.local", f"{FRIEND}:latest:extra", f"{FRIEND}:../latest",
    f"{FRIEND}:sk-" + "X" * 24, f"{FRIEND}:" + "x" * 57,
])
def test_unknown_or_sensitive_model_id_is_hidden_and_has_no_reusable_grant(model):
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=model)
        engine.generate(MESSAGES, model=model)
    assert len(asked) == 2
    assert all(model not in card and '"scope": "request"' in card for card in asked)
    sent = [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen]
    assert sent == [None, "1"] * 2


@pytest.mark.parametrize("model", [
    "deepseek/deepseek-v4.1-flash", "deepseek/deepseek-v4-pro",
    "deepseek/deepseek-v4-pro-0813", "qwen/qwen3.8-27b", "z-ai/glm-5.3-flash",
    "google/gemma-4-31b-it", "google/gemma-4-31b-it:free",
    "shared/ada/org/model-a", "shared/ada/box/tiiny/Qwen/Qwen3.6-35B-A3B",
    "shared/ada/Qwen3.5-0.8B-Q4_K_M.gguf", "shared/ada/model-a.Q4_K_M",
    "shared/ada/model-a.i1-Q4_K_M.GGUF", "shared/ada/model-a.IQ4_XS",
    "shared/ada/qwen2.5vl:7b", "shared/ada/bitnet-1.58bit", "shared/ada/model-a.F16",
    "shared/4070-box/model-a", "shared/a--b/a/b/c/d",
])
def test_a_fixed_cloud_or_nested_shared_model_is_named_and_asked_once(model) -> None:
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=model)
        engine.generate(MESSAGES, model=model)
    card, = asked
    args = json.loads(card.split(" with args ")[1].split("? [taint:")[0])
    assert (args["model"], args["scope"]) == (model, "turn")
    sent = [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen]
    assert sent == [None, "1", "1"]


def test_tagged_ollama_destinations_reuse_only_the_exact_tag() -> None:
    context = _Context()
    executor, asked = _executor(True)
    engine = _engine(context)
    latest = f"{FRIEND}:latest"
    quant = f"{FRIEND}:7b-instruct-q4_K_M.1"
    with model_egress.turn(executor):
        for model in (latest, latest, quant, quant, FRIEND):
            assert engine.generate(MESSAGES, model=model)["content"] == "ok"
    cards = [json.loads(p.split(" with args ")[1].split("? [taint:")[0]) for p in asked]
    assert [(c["model"], c["scope"]) for c in cards] == [
        (latest, "turn"), (quant, "turn"), (FRIEND, "turn"),
    ]
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1", None, "1",
    ]


@pytest.mark.parametrize("prefix", ["AKIA", "ASIA"])
@pytest.mark.parametrize("suffix", ["", "_synthetic"])
def test_aws_style_marker_after_a_tag_colon_is_redacted(prefix, suffix):
    executor, asked = _executor(True)
    model = f"{FRIEND}:{prefix}" + "0" * 16 + suffix
    with model_egress.turn(executor):
        assert model_egress.approve(model)
        assert model_egress.PRIVATE_OK_HEADER not in model_egress.headers(model)
    prompt, = asked
    assert model not in prompt and '"scope": "request"' in prompt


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


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["generate", "stream_full"])
@pytest.mark.parametrize("model", ["any-shared", "shared", "any", ""])
async def test_unpinned_model_requires_consent_for_each_request(lane, model) -> None:
    context = _Context()
    executor, asked = _executor(True)
    send = getattr(_engine(context), lane)
    with model_egress.turn(executor):
        for _ in range(2):
            if lane == "generate":
                send(MESSAGES, model=model)
            else:
                _ = [c async for c in send(MESSAGES, model=model)]
    assert len(asked) == 2
    assert all('"scope": "request"' in p for p in asked)
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"] * 2


def test_adding_a_private_label_requires_renewal() -> None:
    context = _Context()
    executor, asked = _executor(True)
    send = _engine(context).generate
    with model_egress.turn(executor):
        send(MESSAGES, model=FRIEND)
        executor.add_taint(TaintSet.from_labels(TaintLabel.PII))
        send(MESSAGES, model=FRIEND)
        send(MESSAGES, model=FRIEND)
    assert len(asked) == 2
    assert asked[1].endswith("[taint: pii, user_private]")
    assert '"scope": "turn"' in asked[1]
    approved = [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen]
    assert approved == [None, "1", None, "1", "1"]


def test_same_model_id_at_different_recipients_requires_renewal() -> None:
    context = _Context()
    executor, asked = _executor(True)
    first, second = _engine(context), _engine(context)
    second._client.base_url = httpx.URL("http://elsewhere")
    with model_egress.turn(executor):
        first.generate(MESSAGES, model=FRIEND)
        second.generate(MESSAGES, model=FRIEND)
    assert len(asked) == 2
    assert "elsewhere" not in asked[1]


def test_the_approved_retry_keeps_its_original_recipient() -> None:
    context = _Context()
    engine = _engine(context)
    executor, _ = _executor(True)

    def confirm(prompt):
        engine._client.base_url = httpx.URL("http://elsewhere")
        return True

    executor._confirm_callback = confirm
    with model_egress.turn(executor):
        engine.generate(MESSAGES, model=FRIEND)
    assert [request["host"] for request in context.seen] == ["ctx", "ctx"]


@pytest.mark.asyncio
async def test_copied_context_does_not_inherit_the_owners_approval() -> None:
    import asyncio

    context = _Context()
    executor, asked = _executor(True)
    send = _engine(context).generate

    async def child():
        send(MESSAGES, model=FRIEND)

    with model_egress.turn(executor):
        send(MESSAGES, model=FRIEND)
        await asyncio.create_task(child())
        await asyncio.to_thread(send, MESSAGES, model=FRIEND)
    assert len(asked) == 3
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1"] * 3


def test_stopping_during_confirmation_prevents_the_retry() -> None:
    from openjarvis.agents import turn_stop

    context = _Context()
    token = turn_stop.TURN.set(None)
    turn_stop.begin("consent-test-stop")
    executor, _ = _executor(True)
    executor._confirm_callback = lambda _: turn_stop.stop("consent-test-stop")
    try:
        with model_egress.turn(executor), pytest.raises(EngineConnectionError):
            _engine(context).generate(MESSAGES, model=FRIEND)
    finally:
        turn_stop.TURN.reset(token)
    assert len(context.seen) == 1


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


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["sync", "event_stream"])
async def test_chat_agent_loop_reuses_consent_only_for_its_own_run(lane) -> None:
    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.core.events import EventBus
    from openjarvis.server.models import ChatCompletionRequest, ChatMessage
    from openjarvis.server.routes import _get_agent_model_lock, _handle_agent
    from openjarvis.server.stream_bridge import AgentStreamBridge

    class Context(_Context):
        def __call__(self, request):
            response = super().__call__(request)
            if not response.is_success:
                return response
            messages = json.loads(request.content)["messages"]
            if not any(m["role"] == "tool" for m in messages):
                return httpx.Response(200, json={"choices": [{
                    "message": {"tool_calls": [{
                        "id": "call1", "type": "function",
                        "function": {"name": "vault_read", "arguments": "{}"},
                    }]}, "finish_reason": "tool_calls",
                }]})
            if messages[-1]["role"] == "tool":
                return httpx.Response(200, json={"choices": [{
                    "message": {"content": "part "}, "finish_reason": "length",
                }]})
            return response

    context = Context()
    asked = []
    bus = EventBus()
    agent = OrchestratorAgent(_engine(context), FRIEND, bus=bus, tools=[_Vault()])
    agent._executor = ToolExecutor(
        [_Vault()], confirm_callback=lambda prompt: not asked.append(prompt),
        taint_tracking=True,
    )
    for _ in range(2):
        req = ChatCompletionRequest(
            model=FRIEND, messages=[ChatMessage(role="user", content="hi")],
        )
        if lane == "sync":
            result = _handle_agent(agent, FRIEND, req)
            assert result.choices[0].message.content == "part ok"
        else:
            bridge = AgentStreamBridge(
                agent, bus, FRIEND, req, model_lock=_get_agent_model_lock(agent),
            )
            chunks = [json.loads(frame[6:]) async for frame in bridge.stream()
                      if frame.startswith("data: {")]
            assert "".join(c["choices"][0]["delta"].get("content") or ""
                           for c in chunks if "choices" in c) == "part ok"
    assert len(asked) == 2
    approved = [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen]
    assert approved == [None, None, "1", "1"] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("events", [False, True])
async def test_closed_agent_stream_cannot_send_after_a_late_yes(events) -> None:
    import asyncio
    import threading

    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.server.models import ChatCompletionRequest, ChatMessage
    from openjarvis.server.routes import _handle_agent_stream

    entered, release, done = threading.Event(), threading.Event(), threading.Event()

    def confirm(prompt):
        entered.set()
        return release.wait(1)

    context = _Context()
    bus = EventBus()
    agent = OrchestratorAgent(_engine(context), FRIEND, tools=[_Vault()], bus=bus)
    agent._executor = ToolExecutor(
        [_Vault()], confirm_callback=confirm, taint_tracking=True,
    )
    run = agent.run

    def monitored(*args, **kwargs):
        try:
            return run(*args, **kwargs)
        finally:
            done.set()

    agent.run = monitored
    config = JarvisConfig()
    config.server.stream_events = events
    req = ChatCompletionRequest(model=FRIEND, messages=[
        ChatMessage(role="user", content="synthetic@example.invalid"),
    ])
    response = await _handle_agent_stream(
        agent, FRIEND, req, bus=bus, app_config=config,
    )
    frames = aiter(response.body_iterator)
    await anext(frames)
    # The plain stream starts its worker when iteration resumes after the role chunk.
    async def consume():
        async for _ in frames:
            pass

    reader = asyncio.create_task(consume())
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
    finally:
        release.set()
    assert await asyncio.to_thread(done.wait, 1)
    headers, = context.seen
    assert model_egress.PRIVATE_OK_HEADER not in headers


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lane", ["plain", "events", "async", "stop", "disconnect", "asgi24"],
)
async def test_real_gate_releases_wait_and_expires_card_on_cancel(tmp_path, lane):
    import asyncio
    import threading

    from openjarvis.agents import turn_stop
    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.server.app import create_app
    from openjarvis.server.models import ChatCompletionRequest, ChatMessage
    from openjarvis.server.routes import _get_agent_model_lock, _handle_agent_stream
    from openjarvis.tools.approval_store import ApprovalStore

    entered, finished = threading.Event(), threading.Event()
    ids = []

    class Store(ApprovalStore):
        def queue_action(self, *args, **kwargs):
            action = super().queue_action(*args, **kwargs)
            ids.append(action.id)
            entered.set()
            return action

    class Gate(approval_gate.ApprovalGate):
        def confirm_result(self, *args, **kwargs):
            try:
                return super().confirm_result(*args, **kwargs)
            finally:
                finished.set()

    config = JarvisConfig()
    config.server.stream_events = lane == "events"
    config.analytics.enabled = config.traces.enabled = config.security.enabled = False
    config.agent.context_from_memory = False
    req = ChatCompletionRequest(model=FRIEND, messages=[
        ChatMessage(role="user", content="synthetic@example.invalid"),
    ])
    bus = EventBus()
    context = _Context()
    engine = _engine(context)
    store = Store(str(tmp_path / "approvals.db"))
    gate = Gate(store=store, timeout=0.8, poll_interval=0.8, security=_owner_security())
    agent = OrchestratorAgent(engine, FRIEND, tools=[_Vault()], bus=bus)
    agent._executor = ToolExecutor(
        [_Vault()], confirm_callback=gate.confirm, taint_tracking=True,
    )
    turn_stop.begin("consent-test-real-stop")
    disconnect = asyncio.Event()

    async def consume():
        if lane == "disconnect":
            from starlette.types import Message as ASGIMessage

            body = req.model_dump_json().encode()
            sent = False

            async def receive() -> ASGIMessage:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                await disconnect.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                pass

            app = create_app(engine, FRIEND, agent=agent, config=config, bus=bus)
            await app({
                "type": "http", "method": "POST", "path": "/v1/chat/completions",
                "root_path": "", "query_string": b"", "scheme": "http",
                "headers": [(b"content-type", b"application/json")],
            }, receive, send)
        elif lane == "async":
            with model_egress.turn(agent._executor):
                agent._executor.add_taint(TaintSet.from_labels(TaintLabel.PII))
                async for _ in engine.stream_full(MESSAGES, model=FRIEND):
                    pass
        else:
            reply = await _handle_agent_stream(
                agent, FRIEND, req, bus=bus, app_config=config,
            )
            if lane == "asgi24":
                async def receive_disconnect():
                    await disconnect.wait()
                    return {"type": "http.disconnect"}

                async def discard_frame(message):
                    pass

                await reply(
                    {"type": "http", "asgi": {"spec_version": "2.4"}},
                    receive_disconnect, discard_frame,
                )
            else:
                async for _ in reply.body_iterator:
                    pass

    reader = asyncio.create_task(consume())
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        if lane == "stop":
            assert turn_stop.stop("consent-test-real-stop")
        elif lane in {"disconnect", "asgi24"}:
            disconnect.set()
        else:
            reader.cancel()
        finished_promptly = await asyncio.to_thread(finished.wait, 0.25)
        assert finished_promptly, "gate worker still polling"
        assert store.get_action(ids[0]).status == "expired"
        assert len(context.seen) == 1
    finally:
        await asyncio.gather(reader, return_exceptions=True)
        await asyncio.to_thread(finished.wait, 1)
        store.close()
    lock = _get_agent_model_lock(agent)
    assert lock.acquire(timeout=0.25), "agent's lock still held"
    lock.release()


def test_a_stale_context_keeps_taint_but_cannot_reuse_consent():
    from contextvars import copy_context

    context = _Context()
    executor, asked = _executor(True)
    with model_egress.turn(executor):
        _engine(context).generate(MESSAGES, model=FRIEND)
        stale = copy_context()
    executor.reset_taint()
    assert stale.run(model_egress.headers, FRIEND) == {
        model_egress.TAINT_HEADER: "user_private",
    }
    with pytest.raises(EngineConnectionError):
        stale.run(_engine(context).generate, MESSAGES, model=FRIEND)
    assert len(asked) == 1
    assert [h.get("x-pronis-private-ok") for h in context.seen] == [None, "1", None]


class _DecisionStore:
    bus = None

    def __init__(self, status, *, remembered=False):
        self.status = status
        self.remembered = remembered
        self.asked = []

    def get_permission(self, key):
        if self.remembered:
            return type("Rule", (), {"decision": "always_approve"})()
        return None

    def queue_action(self, **kwargs):
        self.asked.append(kwargs)
        return type("Row", (), {"id": "a"})()

    def get_action(self, action_id):
        return type("Row", (), {"status": self.status})()

    def update_status(self, action_id, status):
        self.status = status


def test_cli_ask_reuses_consent_only_within_one_agent_run(monkeypatch):
    from openjarvis.cli.ask import _run_agent
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.core.registry import AgentRegistry

    config = JarvisConfig(security=_owner_security())
    config.skills.enabled = config.traces.enabled = False
    AgentRegistry.register_value(_TwoRounds.agent_id, _TwoRounds)
    store = _DecisionStore("approved")
    monkeypatch.setattr(approval_gate, "_default_store", lambda: store)
    context = _Context()
    engine, bus = _engine(context), EventBus()
    for query in ("first synthetic run", "second synthetic run"):
        result = _run_agent(
            _TwoRounds.agent_id, query, engine, FRIEND, [], config, bus, 0, 100,
            no_context=True,
        )
        assert result.content == "ok"
    assert len(store.asked) == 2
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1",
    ]


@pytest.mark.parametrize("entrypoint", ["wired", "bridge"])
def test_serve_channel_requests_consent_for_each_inbound_run(
    tmp_path, monkeypatch, entrypoint,
):
    from unittest.mock import Mock

    from openjarvis.channels._stubs import ChannelMessage
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.core.registry import AgentRegistry
    from openjarvis.system import JarvisSystem

    config = JarvisConfig(security=_owner_security())
    config.security.taint_tracking = True
    config.sessions.db_path = str(tmp_path / "sessions.db")
    AgentRegistry.register_value(_TwoRounds.agent_id, _TwoRounds)
    store = _DecisionStore("approved")
    monkeypatch.setattr(approval_gate, "_default_store", lambda: store)
    context = _Context()
    system = JarvisSystem(
        config, EventBus(), _engine(context), "vllm", FRIEND,
        agent_name=_TwoRounds.agent_id,
    )
    if entrypoint == "bridge":
        from openjarvis.server.channel_bridge import ChannelBridge
        from openjarvis.server.session_store import SessionStore

        sessions = SessionStore(db_path=str(tmp_path / "channel.db"))
        bridge = ChannelBridge(
            {}, sessions, system.bus, system=system, taint_tracking=True,
        )
        for i in range(2):
            reply = bridge.handle_incoming(str(i), "synthetic@example.invalid", "test")
            assert reply == "ok"
    else:
        channel = Mock()
        system.wire_channel(channel)
        handler = channel.on_message.call_args.args[0]
        for i in range(2):
            handler(ChannelMessage(
                channel="test", sender="synthetic", content="synthetic@example.invalid",
                conversation_id=str(i),
            ))
            assert channel.send.call_args.args[1] == "ok"
    assert len(store.asked) == 2
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1",
    ]


def test_cli_chat_opens_one_consent_scope_per_prompt(monkeypatch):
    from click.testing import CliRunner

    import openjarvis.engine
    from openjarvis.cli import chat_cmd
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.registry import AgentRegistry

    config = JarvisConfig(security=_owner_security())
    config.agent.context_from_memory = False
    config.intelligence.default_model = FRIEND
    AgentRegistry.register_value(_TwoRounds.agent_id, _TwoRounds)
    store = _DecisionStore("approved")
    monkeypatch.setattr(approval_gate, "_default_store", lambda: store)
    context = _Context()
    engine = _engine(context)
    monkeypatch.setattr(chat_cmd, "load_config", lambda **kw: config)
    monkeypatch.setattr(
        openjarvis.engine, "get_engine", lambda *a, **kw: ("vllm", engine),
    )
    result = CliRunner().invoke(
        chat_cmd.chat, ["--agent", _TwoRounds.agent_id], input="first\nsecond\n/quit\n",
    )
    assert result.exit_code == 0, result.output
    assert len(store.asked) == 2, result.output
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", "1", None, "1", "1",
    ]


@pytest.mark.parametrize("change,code", [
    ("disabled", "model_consent_unavailable"), ("removed", "model_consent_no_approver"),
])
def test_model_grant_does_not_survive_policy_changes(change, code):
    security = _owner_security()
    store = _DecisionStore("approved")
    gate = approval_gate.ApprovalGate(store=store, security=security)
    executor, _ = _executor(False)
    executor._confirm_callback = gate.confirm
    context = _Context()
    engine = _engine(context)
    with model_egress.turn(executor):
        assert engine.generate(MESSAGES, model=FRIEND)["content"] == "ok"
        if change == "disabled":
            security.enforce_tool_confirmation = False
        else:
            security.always_ask_approvers.clear()
        with pytest.raises(EngineConnectionError) as err:
            engine.generate(MESSAGES, model=FRIEND)
        assert err.value.code == code
    assert len(store.asked) == 1
    assert [h.get(model_egress.PRIVATE_OK_HEADER) for h in context.seen] == [
        None, "1", None,
    ]


def test_model_send_refuses_a_yes_after_the_confirmation_callback_is_replaced():
    executor, _ = _executor(False)
    context = _Context()

    def stale_yes(prompt):
        executor._confirm_callback = lambda _: False
        return True

    executor._confirm_callback = stale_yes
    with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert err.value.code == "model_consent_unavailable"
    assert len(context.seen) == 1


def test_removing_the_approver_while_waiting_retires_the_pending_card(
    monkeypatch, tmp_path,
):
    from openjarvis.tools.approval_store import ApprovalStore

    security = _owner_security()
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    queue = store.queue_action
    queued_ids = []

    def remove_approver_after_queue(*args, **kwargs):
        action = queue(*args, **kwargs)
        queued_ids.append(action.id)
        security.always_ask_approvers.clear()
        return action

    monkeypatch.setattr(store, "queue_action", remove_approver_after_queue)
    executor, _ = _executor(False)
    gate = approval_gate.ApprovalGate(store=store, security=security, timeout=0.01)
    executor._confirm_callback = gate.confirm
    context = _Context()
    try:
        with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
            _engine(context).generate(MESSAGES, model=FRIEND)
        assert err.value.code == "model_consent_unavailable"
        queued_id, = queued_ids
        row = store.get_action(queued_id)
        assert row is not None and row.status == "expired"
    finally:
        store.close()
    assert len(context.seen) == 1


def test_nested_fresh_turn_cannot_retry_after_outer_talk_cancellation():
    import threading

    cancelled = threading.Event()
    executor, _ = _executor(False)
    context = _Context()

    def late_yes(prompt):
        cancelled.set()
        return True

    executor._confirm_callback = late_yes
    with model_egress.turn(executor, fresh=True, cancelled=cancelled):
        with (
            model_egress.turn(executor, fresh=True),
            pytest.raises(EngineConnectionError),
        ):
            _engine(context).generate(MESSAGES, model=FRIEND)
    assert len(context.seen) == 1


def test_disabled_model_confirmation_does_not_use_cli_tool_fallback():
    security = _owner_security()
    security.enforce_tool_confirmation = False
    executor, asked = _executor(True)
    executor._confirm_callback = approval_gate.make_confirm_callback(
        security, when_off=executor._confirm_callback,
    )
    context = _Context()
    with model_egress.turn(executor), pytest.raises(EngineConnectionError):
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert not asked and len(context.seen) == 1


@pytest.mark.parametrize("approvers", [None, [], [None, "", "  "], "cockpit"])
def test_missing_usable_model_approver_fails_without_opening_the_store(
    monkeypatch, approvers,
):
    from types import SimpleNamespace

    security = SimpleNamespace(
        enforce_tool_confirmation=True, approval_timeout_seconds=0.001,
    )
    if approvers is not None:
        security.always_ask_approvers = approvers
    def open_store():
        pytest.fail("a request without an approver must not even open the store")

    monkeypatch.setattr(approval_gate, "_default_store", open_store)
    executor, _ = _executor(False)
    executor._confirm_callback = approval_gate.make_confirm_callback(security)
    context = _Context()
    with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert err.value.code == "model_consent_no_approver"
    assert "security.always_ask_approvers" in str(err.value)
    assert len(context.seen) == 1


def test_consent_gate_logs_a_traceback_without_raw_exception_or_cause(
    caplog, monkeypatch,
):
    private = "synthetic private detail"

    def open_store():
        try:
            raise ValueError(f"cause: {private}")
        except ValueError as exc:
            raise RuntimeError(f"exception: {private}") from exc

    monkeypatch.setattr(approval_gate, "_default_store", open_store)
    executor, _ = _executor(False)
    executor._confirm_callback = approval_gate.make_confirm_callback(_owner_security())
    context = _Context()
    with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert err.value.code == "model_consent_unavailable"
    assert private not in str(err.value) and private not in caplog.text
    record, = [r for r in caplog.records if r.name == approval_gate.__name__]
    assert record.exc_info is not None and record.exc_info[2] is not None
    assert record.exc_info[1].__cause__ is None
    assert record.exc_info[1].__context__ is None
    assert "in open_store" in caplog.text and len(context.seen) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["generate", "stream_full", "stream"])
@pytest.mark.parametrize(
    "status,suffix", [("denied", "denied"), ("pending", "expired")],
)
async def test_consent_failure_has_an_explicit_engine_code(lane, status, suffix):
    store = _DecisionStore(status)
    gate = approval_gate.ApprovalGate(
        store=store, timeout=0, security=_owner_security(),
    )
    executor, _ = _executor(False)
    executor._confirm_callback = gate.confirm
    context = _Context()
    send = getattr(_engine(context), lane)
    with model_egress.turn(executor), pytest.raises(EngineConnectionError) as err:
        if lane == "generate":
            send(MESSAGES, model=FRIEND)
        else:
            _ = [c async for c in send(MESSAGES, model=FRIEND)]
    assert err.value.code == f"model_consent_{suffix}"
    assert err.value.status is None
    assert len(context.seen) == 1 and len(store.asked) == 1
    assert store.status == suffix


@pytest.mark.parametrize("events", [None, False, True])
@pytest.mark.parametrize(
    "status,suffix",
    [("denied", "denied"), ("pending", "expired"), (None, "no_approver")],
)
def test_chat_returns_a_safe_consent_error(events, status, suffix) -> None:
    from fastapi.testclient import TestClient

    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.server.app import create_app

    class Context(_Context):
        def __call__(self, request):
            response = super().__call__(request)
            if not response.is_success:
                return httpx.Response(403, json={"error": {
                    "message": "never-echo-upstream", "code": "private_context",
                }})
            return response

    config = JarvisConfig()
    config.analytics.enabled = False
    config.traces.enabled = False
    config.security.enabled = False
    config.server.stream_events = bool(events)
    config.agent.context_from_memory = False
    bus = EventBus()
    context = Context()
    engine = _engine(context)
    agent = OrchestratorAgent(engine, FRIEND, tools=[_Vault()], bus=bus)
    store = _DecisionStore(status)
    security = _owner_security()
    if status is None:
        security.always_ask_approvers.clear()
    gate = approval_gate.ApprovalGate(store=store, timeout=0, security=security)
    agent._executor = ToolExecutor(
        [_Vault()], confirm_callback=gate.confirm, taint_tracking=True,
    )
    client = TestClient(create_app(engine, FRIEND, agent=agent, config=config, bus=bus),
                        raise_server_exceptions=False)
    response = client.post("/v1/chat/completions", json={
        "model": FRIEND, "stream": events is not None,
        "messages": [{"role": "user", "content": "synthetic@example.invalid"}],
    })
    if events is None:
        assert response.status_code == 409
        error = response.json()["error"]
    else:
        assert response.status_code == 200
        error, = [json.loads(line[6:])["error"] for line in response.text.splitlines()
                  if line.startswith('data: {"error":')]
    assert error["code"] == f"model_consent_{suffix}"
    assert suffix.replace("_", " ") in error["message"].lower()
    assert "blocked this send" in error["message"].lower()
    assert "stayed on your devices" not in error["message"].lower()
    assert "HTTP 403" not in response.text
    assert "never-echo-upstream" not in response.text
    assert len(context.seen) == 1 and len(store.asked) == (0 if status is None else 1)


@pytest.mark.asyncio
async def test_managed_stream_keeps_its_scope_inside_the_stream(tmp_path) -> None:
    from types import SimpleNamespace

    from openjarvis.agents.manager import AgentManager
    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.agent_manager_routes import _stream_managed_agent

    manager = AgentManager(db_path=str(tmp_path / "agents.db"))
    agent = manager.create_agent(
        name="test", config={"model": FRIEND, "mcp_tools": False},
    )
    config = JarvisConfig()
    config.security.enforce_tool_confirmation = False
    config.memory.db_path = str(tmp_path / "memory.db")
    context = _Context()
    resp = await _stream_managed_agent(
        manager=manager, agent_record=agent, user_content="synthetic@example.invalid",
        message_id="new", engine=_engine(context), bus=None,
        app_state=SimpleNamespace(config=config),
    )
    try:
        async for frame in resp.body_iterator:
            assert model_egress.headers(FRIEND) == {}
            if '"error":' in frame:
                assert "model_consent_unavailable" in frame
                break
        else:
            pytest.fail("private model refusal returned no safe error frame")
    finally:
        await resp.body_iterator.aclose()
        await resp.background()
    assert model_egress.headers(FRIEND) == {}
    assert len(context.seen) == 1


def test_permission_memory_cannot_answer_a_model_consent_card() -> None:
    store = _DecisionStore("denied", remembered=True)
    gate = approval_gate.ApprovalGate(
        store=store, timeout=0, security=_owner_security(),
    )
    executor, _ = _executor(False)
    executor._confirm_callback = gate.confirm
    context = _Context()
    with model_egress.turn(executor), pytest.raises(EngineConnectionError):
        _engine(context).generate(MESSAGES, model=FRIEND)
    assert len(context.seen) == 1 and len(store.asked) == 1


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
        security=_owner_security(),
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
