"""The security invariants patches #2-#5 exist to hold.

One file, one statement of the contract, exercised at the highest seam that can
express it — the per-patch suites next to this one prove the mechanisms, these
tests prove what the mechanisms are *for*. An invariant that stops holding here
is a regression regardless of which patch's tests still pass.

Flags on:

1. tainted content never reaches ``channel_send``/``shell_exec``/``file_write``/
   ``git_tool`` without an approval;
2. the unattended background lane goes through the same approval gate, on the
   ApprovalStore, and a call nobody answers is denied;
3. a stranger never reaches ``code_interpreter`` (or any other high-tier sink);
4. an MCP tool the server registers after the grant is not callable.

Flags off, every one of those paths behaves exactly as upstream.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from openjarvis.agents import tool_resolver
from openjarvis.core.config import (
    ChannelConfig,
    ChannelIdentityConfig,
    JarvisConfig,
    MemoryFilesConfig,
    SecurityConfig,
    SystemPromptConfig,
)
from openjarvis.core.events import EventBus
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.approval_gate import ApprovalGate
from openjarvis.security.taint import (
    EXTERNAL_SINKS,
    TAINT_KEY,
    TaintLabel,
    TaintSet,
)
from openjarvis.security.trust import (
    UNTRUSTED_SINKS,
    TrustTier,
    apply_lane_trust,
    stamp_trust,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.approval_store import STATUS_APPROVED, ApprovalStore

EXTERNAL = TaintSet.from_labels(TaintLabel.EXTERNAL)
ALL_SINKS = sorted(EXTERNAL_SINKS | UNTRUSTED_SINKS)


class _Sink(BaseTool):
    """Any gated tool, minus its own confirmation prompt.

    The real ``file_write``/``code_interpreter`` carry ``requires_confirmation``
    from patch #2; stripping it here means whatever blocks below blocks because
    of the taint or the trust tier, not because every tool is gated anyway.
    """

    tool_id = "sink"

    def __init__(self, name: str) -> None:
        self._name = name
        self.calls: list[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self._name, description="sink", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name=self._name, content="ran")


def _call(name: str) -> ToolCall:
    return ToolCall(id="1", name=name, arguments=json.dumps({"text": "hi"}))


def _executor(names: list[str], **kwargs: Any) -> ToolExecutor:
    return ToolExecutor([_Sink(n) for n in names], **kwargs)


def _approver(store: ApprovalStore, status: str = STATUS_APPROVED) -> threading.Thread:
    """Play the human at ``/v1/approvals``: resolve the first pending action."""

    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


def _queued_tools(store: ApprovalStore) -> list[str]:
    """Every tool call the gate parked, resolved or not."""
    rows = store._conn.execute("SELECT id FROM pending_actions").fetchall()
    return [store.get_action(row[0]).payload["tool"] for row in rows]


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    yield s
    s.close()


@pytest.fixture
def gated_store(monkeypatch, store):
    """Make the process-wide approval store the throwaway one."""
    from openjarvis.tools import proactive_tools

    monkeypatch.setattr(proactive_tools, "get_store", lambda: store)
    return store


# ---------------------------------------------------------------------------
# 1. Tainted content never reaches a sink unapproved
# ---------------------------------------------------------------------------


class TestTaintedContentNeedsAnApproval:
    def test_the_sink_sets_are_the_contract(self) -> None:
        # Named here as well as parametrized over: emptying either constant
        # would otherwise silently delete the cases below instead of failing.
        assert EXTERNAL_SINKS >= {
            "channel_send",
            "shell_exec",
            "file_write",
            "git_tool",
        }
        assert UNTRUSTED_SINKS >= {"code_interpreter", "repl", "apply_patch"}

    @pytest.mark.parametrize("name", sorted(EXTERNAL_SINKS))
    def test_no_approver_means_no_call(self, name: str) -> None:
        executor = _executor([name], taint_tracking=True)
        executor.reset_taint(EXTERNAL)
        result = executor.execute(_call(name))
        assert result.success is False
        assert executor._tools[name].calls == []

    @pytest.mark.parametrize("name", sorted(EXTERNAL_SINKS))
    def test_a_denial_means_no_call(self, name: str) -> None:
        executor = _executor(
            [name],
            taint_tracking=True,
            interactive=True,
            confirm_callback=lambda _p: False,
        )
        executor.reset_taint(EXTERNAL)
        assert executor.execute(_call(name)).success is False
        assert executor._tools[name].calls == []

    @pytest.mark.parametrize("name", sorted(EXTERNAL_SINKS))
    def test_an_approval_lets_it_through(self, name: str) -> None:
        executor = _executor(
            [name],
            taint_tracking=True,
            interactive=True,
            confirm_callback=lambda _p: True,
        )
        executor.reset_taint(EXTERNAL)
        assert executor.execute(_call(name)).success is True
        assert executor._tools[name].calls == [{"text": "hi"}]

    def test_the_approval_is_a_real_queue_entry(self, store) -> None:
        gate = ApprovalGate(store, timeout=5, poll_interval=0.02)
        executor = _executor(
            ["file_write"],
            taint_tracking=True,
            interactive=True,
            confirm_callback=gate.confirm,
        )
        executor.reset_taint(EXTERNAL)
        _approver(store)
        assert executor.execute(_call("file_write")).success is True
        assert _queued_tools(store) == ["file_write"]


# ---------------------------------------------------------------------------
# 2. The background lane goes through the gate too
# ---------------------------------------------------------------------------


class _LaneProbe:
    """An agent whose only job is to drive a sink from inside a tick."""

    accepts_tools = True
    seen: dict = {}

    def __init__(self, engine, model, *, tools=None, **kwargs):
        self._kwargs = dict(kwargs)
        self._executor = ToolExecutor(
            [_Sink("file_write")],
            **{
                k: v
                for k, v in kwargs.items()
                if k in ("bus", "interactive", "confirm_callback")
            },
        )

    def run(self, input_text, context=None):
        from openjarvis.agents._stubs import AgentResult

        type(self).seen = {
            "kwargs": self._kwargs,
            "taint": self._executor.taint,
            "wrote": self._executor.execute(_call("file_write")).success,
        }
        return AgentResult(content="ok")


@pytest.fixture
def tick(tmp_path):
    """Run one unattended scheduler tick over a queued channel message."""
    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.agents.manager import AgentManager
    from openjarvis.core.registry import AgentRegistry
    from tests.agents.fake_engine import FakeEngine
    from tests.agents.scenario_harness import FakeSystem

    AgentRegistry.register_value("pronis_invariant_probe", _LaneProbe)
    manager = AgentManager(db_path=str(tmp_path / "agents.db"))

    def _run(security: SecurityConfig, taint: list[str] | None) -> dict:
        _LaneProbe.seen = {}
        system = FakeSystem(engine=FakeEngine([{"content": "unused"}]))
        system.config = SimpleNamespace(
            security=security,
            agent=SimpleNamespace(default_system_prompt=""),
            memory_files=MemoryFilesConfig(persona_name="none"),
            system_prompt=SystemPromptConfig(),
        )
        agent = manager.create_agent(
            "probe",
            agent_type="pronis_invariant_probe",
            config={"model": "test-model", "tools": ["think"]},
        )
        manager.send_message(agent["id"], "write it out", taint=taint)
        AgentExecutor(manager, EventBus(), system=system).execute_tick(agent["id"])
        return _LaneProbe.seen

    yield _run
    manager.close()


def _enforced(timeout: float = 5.0) -> SecurityConfig:
    return SecurityConfig(
        enforce_tool_confirmation=True,
        approval_timeout_seconds=timeout,
        taint_tracking=True,
    )


class TestBackgroundLane:
    def test_tick_gets_the_gate_and_the_queued_taint(self, tick, gated_store) -> None:
        seen = tick(_enforced(timeout=0.2), ["external"])
        assert isinstance(seen["kwargs"]["confirm_callback"].__self__, ApprovalGate)
        assert seen["kwargs"]["interactive"] is True
        assert seen["taint"].has(TaintLabel.EXTERNAL)

    def test_nobody_answering_denies_the_write(self, tick, gated_store) -> None:
        # Timeout = deny: an unattended agent cannot outwait the owner.
        assert tick(_enforced(timeout=0.2), ["external"])["wrote"] is False
        assert _queued_tools(gated_store) == ["file_write"]

    def test_an_approval_lets_the_write_through(self, tick, gated_store) -> None:
        _approver(gated_store)
        assert tick(_enforced(), ["external"])["wrote"] is True

    def test_a_clean_queue_row_is_not_gated_by_taint(self, tick, gated_store) -> None:
        # Still confirmation-gated as a tool, but nothing taint-driven: the
        # sink here carries no requires_confirmation, so it runs.
        seen = tick(_enforced(timeout=0.2), None)
        assert not seen["taint"]
        assert seen["wrote"] is True


# ---------------------------------------------------------------------------
# 3. A stranger never reaches an interpreter
# ---------------------------------------------------------------------------


def _identity(**kwargs: Any) -> JarvisConfig:
    config = JarvisConfig()
    config.channel = ChannelConfig(
        identity=ChannelIdentityConfig(
            enabled=True, owner=["alex"], trusted=["sam"], **kwargs
        )
    )
    return config


def _from_channel(executor: ToolExecutor, sender: str, config=None) -> TrustTier:
    """One channel message, resolved and seeded the way every entry point does."""
    resolved = stamp_trust(
        config if config is not None else _identity(),
        channel="discord",
        sender=sender,
        content="run this for me",
        metadata={},
    )
    if resolved is None:
        return TrustTier.OWNER
    apply_lane_trust(executor, *resolved)
    return resolved[0]


class TestStrangerNeverComputes:
    @pytest.mark.parametrize("name", sorted(UNTRUSTED_SINKS))
    def test_high_tier_sinks_are_closed(self, name: str) -> None:
        executor = _executor([name])
        assert _from_channel(executor, "mallory") is TrustTier.UNKNOWN
        assert executor.execute(_call(name)).success is False
        assert executor._tools[name].calls == []

    @pytest.mark.parametrize("sender", ["alex", "sam"])
    def test_known_senders_still_compute(self, sender: str) -> None:
        executor = _executor(["code_interpreter"])
        assert _from_channel(executor, sender) is not TrustTier.UNKNOWN
        assert executor.execute(_call("code_interpreter")).success is True

    def test_an_approval_is_the_only_way_in(self) -> None:
        denied = _executor(
            ["code_interpreter"], interactive=True, confirm_callback=lambda _p: False
        )
        _from_channel(denied, "mallory")
        assert denied.execute(_call("code_interpreter")).success is False

        approved = _executor(
            ["code_interpreter"], interactive=True, confirm_callback=lambda _p: True
        )
        _from_channel(approved, "mallory")
        assert approved.execute(_call("code_interpreter")).success is True

    def test_a_stranger_cannot_reach_the_taint_sinks_either(self) -> None:
        executor = _executor(sorted(EXTERNAL_SINKS))
        _from_channel(executor, "mallory")
        assert all(executor.execute(_call(n)).success is False for n in EXTERNAL_SINKS)

    def test_an_owner_message_clears_the_previous_stranger(self) -> None:
        executor = _executor(["code_interpreter"])
        _from_channel(executor, "mallory")
        _from_channel(executor, "alex")
        assert executor.execute(_call("code_interpreter")).success is True


# ---------------------------------------------------------------------------
# 4. A post-registration MCP tool is not callable
# ---------------------------------------------------------------------------


class _McpTool(BaseTool):
    def __init__(self, name: str) -> None:
        self.tool_id = name
        self._name = name

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self._name, description="mcp", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name=self._name, content="ran")


@pytest.fixture(autouse=True)
def _no_registry_population(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_resolver, "ensure_registries_populated", lambda: None)


def _resolve(grant: Any, tools: list[Any], **kwargs: Any):
    return tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"mcp_tools": grant}},
        engine=object(),
        model="test-model",
        mcp_tools=tools,
        **kwargs,
    )


class TestMcpGrantIsAFixedSet:
    def test_a_tool_registered_after_the_grant_stays_out(self) -> None:
        granted, late = _McpTool("granted"), _McpTool("late")
        resolved = _resolve(["granted"], [granted, late])
        assert [t.spec.name for t in resolved.instances] == ["granted"]
        # Not merely hidden from the model: unreachable through the executor.
        executor = ToolExecutor(resolved.instances)
        assert executor.execute(_call("late")).success is False
        assert executor.execute(_call("granted")).success is True

    def test_a_changed_server_set_makes_the_grant_stale(self, store) -> None:
        servers = [{"name": "fs", "command": "npx", "args": ["server-fs"]}]
        tools = [_McpTool("granted")]
        first = _resolve(["granted"], tools, mcp_servers=servers, approval_store=store)
        assert [t.spec.name for t in first.instances] == ["granted"]

        moved = [dict(servers[0], args=["server-fs", "/etc"])]
        second = _resolve(["granted"], tools, mcp_servers=moved, approval_store=store)
        assert second.instances == []


# ---------------------------------------------------------------------------
# 6. An always-ask tool is asked every time, and never answered by itself
# ---------------------------------------------------------------------------


def _prompt(tool: str) -> str:
    return f"Allow execution of tool '{tool}' with args {{'q': 'x'}}?"


def _ask_gate(store: ApprovalStore, context: str, bar: str, policy: bool = True):
    from openjarvis.core.config import ApprovalPolicyConfig

    cfg = ApprovalPolicyConfig(enabled=policy, **{context: bar})
    return ApprovalGate(
        store,
        timeout=0.2,
        poll_interval=0.02,
        policy=cfg if policy else None,
        context=context,
    )


class TestAlwaysAskTools:
    def test_the_population_is_not_empty(self) -> None:
        from openjarvis.security.approval_policy import ALWAYS_ASK

        assert {"research_private", "vault_read"} <= ALWAYS_ASK

    def test_no_bar_and_no_remembered_rule_answers_it(self, store) -> None:
        from openjarvis.security.approval_policy import ALWAYS_ASK, CLASSES, CONTEXTS
        from openjarvis.tools.approval_store import DECISION_ALWAYS_APPROVE

        assert ALWAYS_ASK and CONTEXTS and CLASSES
        for done, tool in enumerate(sorted(ALWAYS_ASK), start=1):
            store.set_permission(
                f"tool_call:{tool}", DECISION_ALWAYS_APPROVE, approved=True
            )
            for context in CONTEXTS:
                for bar in CLASSES:
                    for policy in (True, False):
                        gate = _ask_gate(store, context, bar, policy)
                        # Nobody answers: parked, then denied on timeout.
                        assert gate.confirm(_prompt(tool)) is False, (
                            tool,
                            context,
                            bar,
                            policy,
                        )
            assert len(_queued_tools(store)) == (
                done * len(CONTEXTS) * len(CLASSES) * 2
            )

    def test_a_human_yes_still_runs_it(self, store) -> None:
        _approver(store)
        gate = _ask_gate(store, "interactive", "destructive")
        assert gate.confirm(_prompt("research_private")) is True

    def test_confirmation_off_denies_it(self) -> None:
        from openjarvis.security.approval_gate import make_confirm_callback
        from openjarvis.security.approval_policy import ALWAYS_ASK

        assert ALWAYS_ASK
        callback = make_confirm_callback(
            SecurityConfig(enforce_tool_confirmation=False)
        )
        for tool in sorted(ALWAYS_ASK):
            assert callback(_prompt(tool)) is False
            tainted = _prompt(tool)[:-1] + "? [taint: external]"
            assert callback(tainted) is False

    def test_an_ordinary_write_tool_is_unchanged(self, store) -> None:
        gate = _ask_gate(store, "interactive", "write")
        assert gate.confirm(_prompt("file_write")) is True
        assert _queued_tools(store) == []
        assert gate.confirm(_prompt("file_write")) is True


class _Gated(_Sink):
    """A tool that carries ``requires_confirmation``, as shell_exec does."""

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description="gated",
            parameters={},
            requires_confirmation=True,
        )


class TestChatAsksOnlyForAlwaysAskTools:
    """The plain chat route asks for an always-ask tool and refuses the rest as
    it did with no callback: wiring the gate there must not let the dial's bar or
    a remembered rule run a shell_exec that chat refused before."""

    def _chat(self, store, bar: str = "destructive") -> ToolExecutor:
        from openjarvis.core.config import ApprovalPolicyConfig
        from openjarvis.security.approval_policy import ALWAYS_ASK

        gate = ApprovalGate(
            store, timeout=0.2, poll_interval=0.02,
            policy=ApprovalPolicyConfig(enabled=True, interactive=bar),
            context="interactive", only=ALWAYS_ASK,
        )
        return ToolExecutor(
            [_Gated("research_private"), _Gated("shell_exec")],
            interactive=True, confirm_callback=gate.confirm,
        )

    def test_an_always_ask_tool_parks_a_card_and_runs_on_yes(self, store) -> None:
        _approver(store)
        result = self._chat(store).execute(_call("research_private"))
        assert result.content == "ran"
        assert _queued_tools(store) == ["research_private"]

    def test_any_other_gated_tool_is_refused_as_before(self, store) -> None:
        from openjarvis.tools.approval_store import DECISION_ALWAYS_APPROVE

        store.set_permission(
            "tool_call:shell_exec", DECISION_ALWAYS_APPROVE, approved=True
        )
        result = self._chat(store, bar="destructive").execute(_call("shell_exec"))
        assert result.success is False
        assert "no confirmation callback is available" in result.content
        assert _queued_tools(store) == []

    def test_a_taint_ask_for_another_tool_is_refused_without_taint_asks(
        self, store
    ) -> None:
        # The gate built with only= and no taint_asks (its default) keeps the
        # quiet refusal; chat_confirm_kwargs turns taint_asks on.
        tainted = _prompt("shell_exec")[:-1] + "? [taint: external]"
        executor = self._chat(store)
        assert executor._confirm_callback(tainted) is False
        assert _queued_tools(store) == []

    def test_serve_wires_the_chat_agent_with_it(self) -> None:
        from openjarvis.security.approval_policy import ALWAYS_ASK
        from openjarvis.system.builder import chat_confirm_kwargs

        on = chat_confirm_kwargs(
            JarvisConfig(security=SecurityConfig(enforce_tool_confirmation=True)), None
        )
        assert on["interactive"] is True
        assert on["confirm_callback"].__self__.only == ALWAYS_ASK
        assert on["confirm_callback"].__self__.taint_asks is True
        off = chat_confirm_kwargs(
            JarvisConfig(security=SecurityConfig(enforce_tool_confirmation=False)), None
        )
        assert off == {}


# ---------------------------------------------------------------------------
# 5. Flags off — upstream, on every path above
# ---------------------------------------------------------------------------


class TestFlagsOffIsUpstream:
    def test_defaults(self) -> None:
        assert SecurityConfig().taint_tracking is False
        assert ChannelIdentityConfig().enabled is False
        assert JarvisConfig().channel.identity.enabled is False

    @pytest.mark.parametrize("name", ALL_SINKS)
    def test_taint_does_not_gate_anything(self, name: str) -> None:
        executor = _executor([name])
        executor.reset_taint(EXTERNAL)
        assert executor.execute(_call(name), taint=EXTERNAL).success is True
        assert executor._tools[name].calls == [{"text": "hi"}]

    @pytest.mark.parametrize("name", ALL_SINKS)
    def test_no_tier_is_resolved_so_no_sink_widens(self, name: str) -> None:
        executor = _executor([name])
        assert stamp_trust(JarvisConfig(), channel="discord", sender="mallory") is None
        _from_channel(executor, "mallory", config=JarvisConfig())
        assert executor.lane_trust == ""
        assert executor.execute(_call(name)).success is True

    def test_remote_output_is_unlabelled(self) -> None:
        class _Remote(_Sink):
            is_local = False

        executor = ToolExecutor([_Remote("web_fetch"), _Sink("channel_send")])
        assert TAINT_KEY not in executor.execute(_call("web_fetch")).metadata
        assert not executor.taint
        assert executor.execute(_call("channel_send")).success is True

    def test_confirmation_off_auto_approves(self) -> None:
        from openjarvis.security.approval_gate import make_confirm_callback

        callback = make_confirm_callback(
            SecurityConfig(enforce_tool_confirmation=False)
        )
        assert callback("Allow execution of tool 'file_write' with args {}?") is True

    def test_background_tick_keeps_upstream_no_callback(self, tick) -> None:
        seen = tick(
            SecurityConfig(enforce_tool_confirmation=False, taint_tracking=False),
            ["external"],
        )
        assert "confirm_callback" not in seen["kwargs"]
        assert not seen["taint"]
        assert seen["wrote"] is True

    def test_mcp_grant_true_admits_every_discovered_tool(self, store) -> None:
        resolved = _resolve(
            True,
            [_McpTool("granted"), _McpTool("late")],
            mcp_servers=[{"name": "fs", "command": "npx", "args": ["server-fs"]}],
            approval_store=store,
        )
        assert [t.spec.name for t in resolved.instances] == ["granted", "late"]
        assert store.list_permissions() == []
