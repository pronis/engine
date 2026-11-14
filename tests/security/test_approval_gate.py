"""Approval gate — ``security.enforce_tool_confirmation`` made real (patch #2).

Flag off keeps upstream's auto-approve at every site; flag on parks the tool
call in the ApprovalStore and waits for ``/v1/approvals``. No decision is a
denial, and a denial is a tool error the agent sees, never an exception.
"""

from __future__ import annotations

import threading
import time
from typing import Any
from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import SecurityConfig
from openjarvis.core.events import EventBus, EventType
from openjarvis.security.approval_gate import (
    ACTION_TYPE,
    ApprovalGate,
    is_enforced,
    make_confirm_callback,
)
from openjarvis.security.audit import AuditLogger
from openjarvis.security.types import SecurityEventType
from openjarvis.tools._stubs import (
    BaseTool,
    ToolCall,
    ToolExecutor,
    ToolResult,
    ToolSpec,
)
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    ApprovalStore,
)

PROMPT = "Allow execution of tool 'file_write' with args {'path': 'x'}?"


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


def _resolve_later(store: ApprovalStore, status: str) -> threading.Thread:
    """Play the approver: resolve the first pending action once it appears."""

    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def _on(timeout: float = 5.0) -> SecurityConfig:
    return SecurityConfig(
        enforce_tool_confirmation=True, approval_timeout_seconds=timeout
    )


def _off() -> SecurityConfig:
    return SecurityConfig(enforce_tool_confirmation=False)


class _Dangerous(BaseTool):
    tool_id = "dangerous"

    def __init__(self) -> None:
        self.calls = 0

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="dangerous", description="", requires_confirmation=True)

    def execute(self, **params: Any) -> ToolResult:
        self.calls += 1
        return ToolResult(tool_name="dangerous", content="ran", success=True)


# ---------------------------------------------------------------------------
# The flag
# ---------------------------------------------------------------------------


class TestFlag:
    def test_upstream_default_is_on(self) -> None:
        sc = SecurityConfig()
        assert sc.enforce_tool_confirmation is True
        assert sc.approval_timeout_seconds == 600.0

    def test_off_is_upstream_auto_approve(self, store) -> None:
        cb = make_confirm_callback(_off(), store=store)
        assert cb(PROMPT) is True
        assert store.list_pending() == []

    def test_off_with_when_off_none_leaves_unattended_lane_alone(self) -> None:
        assert make_confirm_callback(_off(), when_off=None) is None

    def test_on_returns_a_gate(self, store) -> None:
        cb = make_confirm_callback(_on(), store=store)
        assert cb is not None and cb.__self__.__class__ is ApprovalGate
        assert make_confirm_callback(_on(), store=store, when_off=None) is not None

    def test_missing_or_mocked_config_is_not_enforced(self) -> None:
        assert is_enforced(None) is False
        assert is_enforced(MagicMock()) is False
        assert make_confirm_callback(MagicMock())(PROMPT) is True


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


class TestGate:
    def test_approved_via_store(self, store) -> None:
        t = _resolve_later(store, STATUS_APPROVED)
        assert make_confirm_callback(_on(), store=store)(PROMPT) is True
        t.join()
        [action] = [a for a in _all_actions(store) if a.action_type == ACTION_TYPE]
        assert action.permission_key == "tool_call:file_write"
        assert action.payload["tool"] == "file_write"
        assert action.status == STATUS_APPROVED

    def test_denied_via_store(self, store) -> None:
        t = _resolve_later(store, STATUS_DENIED)
        assert make_confirm_callback(_on(), store=store)(PROMPT) is False
        t.join()

    def test_timeout_is_denial_and_expires_the_action(self, store) -> None:
        gate = ApprovalGate(store, timeout=0.2, poll_interval=0.02)
        t0 = time.monotonic()
        assert gate.confirm(PROMPT) is False
        assert time.monotonic() - t0 < 3
        [action] = _all_actions(store)
        assert action.status == STATUS_EXPIRED
        assert store.list_pending() == []

    def test_remembered_permission_short_circuits(self, store) -> None:
        store.set_permission("tool_call:file_write", DECISION_ALWAYS_APPROVE)
        assert ApprovalGate(store, timeout=0.1).confirm(PROMPT) is True
        store.set_permission("tool_call:file_write", DECISION_ALWAYS_DENY)
        assert ApprovalGate(store, timeout=0.1).confirm(PROMPT) is False
        assert _all_actions(store) == []

    def test_unrecognised_prompt_still_gated(self, store) -> None:
        gate = ApprovalGate(store, timeout=0.05, poll_interval=0.01)
        assert gate.confirm("something else") is False
        [action] = _all_actions(store)
        assert action.permission_key == "tool_call:unknown"

    def test_store_failure_denies_instead_of_raising(self, store) -> None:
        store.close()
        assert ApprovalGate(store, timeout=0.1).confirm(PROMPT) is False

    def test_publishes_requested_and_resolved(self, store) -> None:
        bus = EventBus()
        seen: list = []
        bus.subscribe(EventType.APPROVAL_REQUESTED, seen.append)
        bus.subscribe(EventType.APPROVAL_RESOLVED, seen.append)
        gate = ApprovalGate(store, timeout=5, bus=bus)
        t = _resolve_later(store, STATUS_APPROVED)
        assert gate.confirm(PROMPT) is True
        t.join()
        assert [e.event_type for e in seen] == [
            EventType.APPROVAL_REQUESTED,
            EventType.APPROVAL_RESOLVED,
        ]
        assert seen[0].data["permission_key"] == "tool_call:file_write"
        assert seen[1].data == {
            "id": seen[0].data["id"],
            "status": STATUS_APPROVED,
            "decision_at": seen[1].data["decision_at"],
        }

    def test_timeout_publishes_expired(self, store) -> None:
        bus = EventBus()
        seen: list = []
        bus.subscribe(EventType.APPROVAL_RESOLVED, seen.append)
        ApprovalGate(store, timeout=0.05, poll_interval=0.01, bus=bus).confirm(PROMPT)
        assert [e.data["status"] for e in seen] == [STATUS_EXPIRED]


def _all_actions(store: ApprovalStore) -> list:
    rows = store._conn.execute("SELECT id FROM pending_actions").fetchall()
    return [store.get_action(r[0]) for r in rows]


# ---------------------------------------------------------------------------
# Through ToolExecutor — denial is a tool error the agent handles
# ---------------------------------------------------------------------------


class TestSecretPath:
    def test_a_secret_call_queues_past_a_remembered_rule_and_a_bar(
        self, store, tmp_path, monkeypatch
    ) -> None:
        from openjarvis.core.config import ApprovalPolicyConfig

        monkeypatch.setenv("HOME", str(tmp_path))
        store.set_permission(
            "tool_call:file_read", DECISION_ALWAYS_APPROVE, approved=True
        )
        gate = ApprovalGate(
            store, timeout=0.2, poll_interval=0.02,
            policy=ApprovalPolicyConfig(enabled=True, autonomous="destructive"),
        )
        plain = "Allow execution of tool 'file_read' with args {'path': 'notes.md'}?"
        secret = (
            "Allow execution of tool 'file_read' with args "
            "{'path': '~/.config/hai/tokens/cockpit'}?"
        )
        assert gate.confirm(plain) is True
        assert store.list_pending() == []
        assert gate.confirm(secret) is False  # parked, then timed out
        [action] = _all_actions(store)
        assert action.payload["secret"] is True

    def test_without_a_policy_a_remembered_rule_still_does_not_answer(
        self, store
    ) -> None:
        store.set_permission(
            "tool_call:file_read", DECISION_ALWAYS_APPROVE, approved=True
        )
        gate = ApprovalGate(store, timeout=0.2, poll_interval=0.02)
        assert gate.confirm(
            "Allow execution of tool 'file_read' with args {'path': '~/.config/hai/x'}?"
        ) is False
        assert len(_all_actions(store)) == 1

    def test_a_remembered_deny_still_refuses_it(self, store) -> None:
        store.set_permission(
            "tool_call:file_read", DECISION_ALWAYS_DENY, approved=False
        )
        gate = ApprovalGate(store, timeout=0.2, poll_interval=0.02)
        assert gate.confirm(
            "Allow execution of tool 'file_read' with args {'path': '~/.config/hai/x'}?"
        ) is False
        assert _all_actions(store) == []


class TestToolExecutor:
    def _executor(self, tool: _Dangerous, cb) -> ToolExecutor:
        return ToolExecutor([tool], interactive=True, confirm_callback=cb)

    def test_denied_returns_tool_error(self, store) -> None:
        tool = _Dangerous()
        cb = make_confirm_callback(_on(timeout=0.1), store=store)
        result = self._executor(tool, cb).execute(
            ToolCall(id="1", name="dangerous", arguments="{}")
        )
        assert result.success is False
        assert "denied" in result.content
        assert tool.calls == 0

    def test_approved_runs(self, store) -> None:
        tool = _Dangerous()
        t = _resolve_later(store, STATUS_APPROVED)
        result = self._executor(
            tool, make_confirm_callback(_on(), store=store)
        ).execute(ToolCall(id="1", name="dangerous", arguments="{}"))
        t.join()
        assert result.success is True and tool.calls == 1

    def test_flag_off_runs_without_touching_store(self, store) -> None:
        tool = _Dangerous()
        result = self._executor(
            tool, make_confirm_callback(_off(), store=store)
        ).execute(ToolCall(id="1", name="dangerous", arguments="{}"))
        assert result.success is True and _all_actions(store) == []


# ---------------------------------------------------------------------------
# /v1/approvals resolves a waiting gate
# ---------------------------------------------------------------------------


class TestApprovalRoutes:
    @pytest.fixture
    def client(self, store):
        fastapi = pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        from openjarvis.server import approval_routes as ar

        app = fastapi.FastAPI()
        app.include_router(ar.router)
        original = ar._store
        ar._store = store
        try:
            yield TestClient(app)
        finally:
            ar._store = original

    def test_approve_endpoint_unblocks_gate(self, store, client) -> None:
        results: list = []
        gate = ApprovalGate(store, timeout=5, poll_interval=0.02)
        worker = threading.Thread(target=lambda: results.append(gate.confirm(PROMPT)))
        worker.start()
        deadline = time.monotonic() + 5
        pending: list = []
        while not pending and time.monotonic() < deadline:
            pending = client.get("/v1/approvals/pending").json()["actions"]
            time.sleep(0.01)
        assert pending[0]["action_type"] == ACTION_TYPE
        assert (
            client.post(f"/v1/approvals/{pending[0]['id']}/approve").status_code == 200
        )
        worker.join(timeout=5)
        assert results == [True]

    def test_deny_endpoint_denies_gate(self, store, client) -> None:
        results: list = []
        gate = ApprovalGate(store, timeout=5, poll_interval=0.02)
        worker = threading.Thread(target=lambda: results.append(gate.confirm(PROMPT)))
        worker.start()
        deadline = time.monotonic() + 5
        pending: list = []
        while not pending and time.monotonic() < deadline:
            pending = client.get("/v1/approvals/pending").json()["actions"]
            time.sleep(0.01)
        client.post(f"/v1/approvals/{pending[0]['id']}/deny")
        worker.join(timeout=5)
        assert results == [False]

    def test_routes_share_the_process_store(self) -> None:
        from openjarvis.server import approval_routes as ar
        from openjarvis.tools import proactive_tools

        original_routes, original_tools = ar._store, proactive_tools._store
        ar._store = proactive_tools._store = None
        try:
            assert ar._get_store() is proactive_tools.get_store()
        finally:
            ar._store, proactive_tools._store = original_routes, original_tools


# ---------------------------------------------------------------------------
# ToolSpec audit — every code/file/message tool is gated
# ---------------------------------------------------------------------------


def _dangerous_tools() -> list:
    from openjarvis.tools.apply_patch import ApplyPatchTool
    from openjarvis.tools.channel_tools import ChannelSendTool
    from openjarvis.tools.code_interpreter import CodeInterpreterTool
    from openjarvis.tools.code_interpreter_docker import DockerCodeInterpreterTool
    from openjarvis.tools.docker_shell_exec import DockerShellExecTool
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.tools.repl import ReplTool
    from openjarvis.tools.shell_exec import ShellExecTool

    return [
        CodeInterpreterTool(),
        DockerCodeInterpreterTool(),
        ReplTool(),
        DockerShellExecTool(),
        ShellExecTool(),
        FileWriteTool(),
        ApplyPatchTool(),
        ChannelSendTool(),
    ]


class TestDangerousSpecs:
    @pytest.mark.parametrize("tool", _dangerous_tools(), ids=lambda t: t.spec.name)
    def test_requires_confirmation(self, tool) -> None:
        assert tool.spec.requires_confirmation is True

    def test_read_only_tools_stay_open(self) -> None:
        from openjarvis.tools.calculator import CalculatorTool
        from openjarvis.tools.channel_tools import ChannelListTool, ChannelStatusTool

        for tool in (CalculatorTool(), ChannelListTool(), ChannelStatusTool()):
            assert tool.spec.requires_confirmation is False

    def test_gated_tool_fails_closed_without_callback(self) -> None:
        from openjarvis.tools.file_write import FileWriteTool

        result = ToolExecutor([FileWriteTool()]).execute(
            ToolCall(
                id="1", name="file_write", arguments='{"path": "x", "content": ""}'
            )
        )
        assert result.success is False and "requires confirmation" in result.content


# ---------------------------------------------------------------------------
# MCP destructiveHint → requires_confirmation
# ---------------------------------------------------------------------------


class TestMCPDestructiveHint:
    def test_hint_maps_to_requires_confirmation(self) -> None:
        from openjarvis.mcp.client import MCPClient
        from openjarvis.mcp.server import MCPServer
        from openjarvis.mcp.transport import InProcessTransport
        from openjarvis.tools.calculator import CalculatorTool
        from openjarvis.tools.code_interpreter import CodeInterpreterTool

        server = MCPServer([CalculatorTool(), CodeInterpreterTool()])
        client = MCPClient(InProcessTransport(server))
        client.initialize()
        specs = {t.name: t for t in client.list_tools()}
        assert specs["code_interpreter"].requires_confirmation is True
        assert specs["calculator"].requires_confirmation is False

    def test_missing_annotations_stay_open(self) -> None:
        from openjarvis.mcp.client import MCPClient

        client = MCPClient.__new__(MCPClient)
        client._send = lambda method, params=None: MagicMock(  # type: ignore[assignment]
            result={
                "tools": [
                    {"name": "plain", "inputSchema": {}},
                    {"name": "annotated_ro", "annotations": {"readOnlyHint": True}},
                    {"name": "boom", "annotations": {"destructiveHint": True}},
                ]
            }
        )
        specs = {t.name: t.requires_confirmation for t in client.list_tools()}
        assert specs == {"plain": False, "annotated_ro": False, "boom": True}


# ---------------------------------------------------------------------------
# AuditLogger hears tool, denial and approval events
# ---------------------------------------------------------------------------


class TestAuditSubscription:
    def test_tool_and_approval_events_are_logged(self, tmp_path) -> None:
        bus = EventBus()
        audit = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        bus.publish(EventType.TOOL_CALL_START, {"tool": "file_write", "arguments": {}})
        bus.publish(EventType.TOOL_CALL_END, {"tool": "file_write", "success": True})
        bus.publish(
            EventType.CAPABILITY_DENIED, {"tool": "shell_exec", "capability": "shell"}
        )
        bus.publish(
            EventType.TAINT_VIOLATION, {"tool": "shell_exec", "violation": "ext"}
        )
        bus.publish(EventType.APPROVAL_REQUESTED, {"id": "a1", "permission_key": "k"})
        bus.publish(EventType.APPROVAL_RESOLVED, {"id": "a1", "status": STATUS_DENIED})
        assert audit.count() == 6
        by_type = {e.event_type for e in audit.query()}
        assert by_type == {
            SecurityEventType.TOOL_CALL,
            SecurityEventType.TOOL_BLOCKED,
            SecurityEventType.TOOL_APPROVAL,
        }
        denied = audit.query(event_type=SecurityEventType.TOOL_APPROVAL.value)
        assert {e.action_taken for e in denied} == {STATUS_DENIED, "approval_requested"}
        assert audit.verify_chain() == (True, None)
        audit.close()

    def test_store_events_reach_audit_through_bus(self, tmp_path, store) -> None:
        bus = EventBus()
        audit = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        ApprovalGate(store, timeout=0.05, poll_interval=0.01, bus=bus).confirm(PROMPT)
        previews = [e.content_preview for e in audit.query()]
        assert previews.count("tool_call:file_write") == 1  # requested
        assert audit.count() == 2  # requested + expired
        audit.close()


# ---------------------------------------------------------------------------
# Scheduled / background lane — AgentExecutor ticks pass the same gate
# ---------------------------------------------------------------------------


class _KwargCapturingAgent:
    accepts_tools = True
    captured: dict = {}

    def __init__(self, engine, model, *, tools=None, **kwargs):
        type(self).captured = dict(kwargs)

    def run(self, input_text, context=None):
        from openjarvis.agents._stubs import AgentResult

        return AgentResult(content="captured")


class TestAgentExecutorLane:
    @pytest.fixture
    def tick(self, tmp_path):
        from types import SimpleNamespace

        from openjarvis.agents.executor import AgentExecutor
        from openjarvis.agents.manager import AgentManager
        from openjarvis.core.config import MemoryFilesConfig, SystemPromptConfig
        from openjarvis.core.registry import AgentRegistry
        from tests.agents.fake_engine import FakeEngine
        from tests.agents.scenario_harness import FakeSystem

        AgentRegistry.register_value("kwarg_capture_probe", _KwargCapturingAgent)
        manager = AgentManager(db_path=str(tmp_path / "agents.db"))

        def _run(security: Any, preset=None) -> dict:
            _KwargCapturingAgent.captured = {}
            system = FakeSystem(engine=FakeEngine([{"content": "unused"}]))
            system.config = SimpleNamespace(
                security=security,
                agent=SimpleNamespace(default_system_prompt=""),
                memory_files=MemoryFilesConfig(persona_name="none"),
                system_prompt=SystemPromptConfig(),
            )
            agent = manager.create_agent(
                "probe",
                agent_type="kwarg_capture_probe",
                config={"model": "test-model", "tools": ["think"]},
            )
            executor = AgentExecutor(manager, EventBus(), system=system)
            if preset is not None:
                executor._confirm_callback = preset
            executor.execute_tick(agent["id"])
            return _KwargCapturingAgent.captured

        yield _run
        manager.close()

    def test_flag_on_gives_scheduled_ticks_the_gate(self, tick) -> None:
        captured = tick(_on())
        assert captured["interactive"] is True
        assert isinstance(captured["confirm_callback"].__self__, ApprovalGate)

    def test_flag_off_keeps_upstream_no_callback(self, tick) -> None:
        captured = tick(_off())
        assert "confirm_callback" not in captured
        assert "interactive" not in captured

    def test_cli_preset_callback_wins(self, tick) -> None:
        def preset(_prompt: str) -> bool:
            return True

        assert tick(_on(), preset=preset)["confirm_callback"] is preset


def test_one_store_serves_two_threads_without_a_broken_commit(tmp_path) -> None:
    """The gate's thread queues while the answering thread decides: unlocked, the
    shared connection raised "cannot commit - no transaction is active" and the
    card was lost, so the call was denied."""
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    errors: list[BaseException] = []

    def churn() -> None:
        try:
            for _ in range(300):
                action = store.queue_action("t", "d", {}, "k", "t")
                store.update_status(action.id, STATUS_APPROVED)
        except BaseException as exc:  # noqa: BLE001 - the test reports any
            errors.append(exc)

    threads = [threading.Thread(target=churn) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(store.list_approved()) == 1200
