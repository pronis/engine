"""ACP client against the fake stdio agent: handshake, streaming, permissions.

Every permission the agent asks for parks in the ApprovalStore and blocks
until resolved; deny and timeout both reject, and a remembered rule answers
without parking anything.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from openjarvis.acp import PROTOCOL_VERSION, ACPClient, ACPError, to_acp_mcp_server
from openjarvis.acp.permissions import ACTION_TYPE
from openjarvis.core.events import EventBus, EventType
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    ApprovalStore,
)

FAKE = [sys.executable, str(Path(__file__).with_name("fake_agent.py"))]


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


@pytest.fixture
def bus():
    return EventBus(record_history=True)


@pytest.fixture
def client(store, bus):
    c = ACPClient(FAKE, bus=bus, approval_store=store,
                  permission_timeout=5.0, request_timeout=20.0)
    yield c
    c.close()


def _resolve_later(store: ApprovalStore, status: str) -> threading.Thread:
    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.02)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def _kinds(bus: EventBus, event_type: EventType) -> list:
    return [e.data for e in bus.history if e.event_type == event_type]


def test_handshake_and_new_session_carries_mcp_servers(client):
    init = client.initialize()
    assert init["protocolVersion"] == PROTOCOL_VERSION
    assert client.agent_info["name"] == "fake-acp-agent"

    with client._conn._pending_lock:  # nothing left waiting after the reply
        assert client._conn._pending == {}

    servers = [
        {"name": "calc", "command": "python", "args": ["-m", "calc"],
         "env": {"A": "1"}},
        {"name": "hub", "url": "http://localhost:1/mcp", "token": "t"},
        {"name": "old", "url": "http://localhost:2/sse", "transport": "sse"},
    ]
    session_id = client.new_session("/tmp", servers)
    assert session_id == "sess-1"
    # Reading the echo back through a prompt is not needed: the fake agent
    # copies session/new params into _meta of its reply.
    raw = client._conn.request("session/new", {"cwd": "/w", "mcpServers": [
        to_acp_mcp_server(s) for s in servers[:1]]}, timeout=5)
    assert raw["_meta"]["mcpServers"] == [
        {"name": "calc", "command": "python", "args": ["-m", "calc"],
         "env": [{"name": "A", "value": "1"}]}
    ]


def test_new_session_drops_mcp_transports_the_agent_lacks(client, monkeypatch):
    client.initialize()
    seen = {}
    real = client._conn.request

    def spy(method, params=None, *, timeout):
        seen[method] = params
        return real(method, params, timeout=timeout)

    monkeypatch.setattr(client._conn, "request", spy)
    client.new_session("/tmp", [
        {"name": "calc", "command": "python"},
        {"name": "hub", "url": "http://localhost:1/mcp", "token": "t"},
        {"name": "old", "url": "http://localhost:2/sse", "transport": "sse"},
    ])
    sent = seen["session/new"]["mcpServers"]
    assert [s["name"] for s in sent] == ["calc", "hub"]  # sse unsupported
    assert sent[1] == {"type": "http", "name": "hub", "url": "http://localhost:1/mcp",
                       "headers": [{"name": "Authorization", "value": "Bearer t"}]}


def test_prompt_streams_chunks_onto_the_bus(client, bus):
    client.initialize()
    sid = client.new_session("/tmp")
    result = client.prompt(sid, "hello")
    assert result.stop_reason == "end_turn"
    assert result.text == "Hello world"

    steps = _kinds(bus, EventType.TRACE_STEP)
    assert [s["kind"] for s in steps] == [
        "agent_message_chunk", "agent_thought_chunk", "agent_message_chunk"]
    assert steps[1]["text"] == "thinking"
    assert _kinds(bus, EventType.AGENT_TURN_START)[0]["session_id"] == sid
    assert _kinds(bus, EventType.AGENT_TURN_END)[0]["stop_reason"] == "end_turn"


def test_permission_approved_via_store(client, store, bus):
    client.initialize()
    sid = client.new_session("/tmp")
    approver = _resolve_later(store, STATUS_APPROVED)
    result = client.prompt(sid, "tool")
    approver.join()
    assert result.text == "ran:allow"  # allow_once, never allow_always

    action = store.get_action(_only_action(store))
    assert action.action_type == ACTION_TYPE
    assert action.permission_key == "acp_tool_call:execute:Run `ls`"
    assert action.payload["raw_input"] == {"command": "ls"}
    assert action.status == STATUS_APPROVED

    start = _kinds(bus, EventType.TOOL_CALL_START)[0]
    assert start["tool"] == "Run `ls`" and start["tool_kind"] == "execute"
    end = _kinds(bus, EventType.TOOL_CALL_END)[0]
    assert end["success"] is True and end["result"] == {"stdout": "a b c"}
    assert end["tool"] == "Run `ls`"


def _only_action(store: ApprovalStore) -> str:
    rows = store._conn.execute("SELECT id FROM pending_actions").fetchall()
    assert len(rows) == 1
    return rows[0][0]


def test_permission_denied_via_store(client, store, bus):
    client.initialize()
    sid = client.new_session("/tmp")
    denier = _resolve_later(store, STATUS_DENIED)
    result = client.prompt(sid, "tool")
    denier.join()
    assert result.text == "refused:reject"
    assert store.get_action(_only_action(store)).status == STATUS_DENIED
    assert _kinds(bus, EventType.TOOL_CALL_END)[0]["success"] is False


def test_permission_timeout_is_a_rejection(store, bus):
    client = ACPClient(FAKE, bus=bus, approval_store=store,
                       permission_timeout=0.3, request_timeout=20.0)
    try:
        client.initialize()
        sid = client.new_session("/tmp")
        result = client.prompt(sid, "tool")
    finally:
        client.close()
    assert result.text == "refused:reject"
    assert store.get_action(_only_action(store)).status == STATUS_EXPIRED


@pytest.mark.parametrize(
    "key,decision,expected",
    [
        ("acp_tool_call:execute", DECISION_ALWAYS_APPROVE, "ran:allow"),
        ("acp_tool_call:execute:Run `ls`", DECISION_ALWAYS_APPROVE, "ran:allow"),
        ("acp_tool_call:execute", DECISION_ALWAYS_DENY, "refused:reject"),
    ],
)
def test_permission_memory_answers_without_parking(client, store, key, decision,
                                                   expected):
    store.set_permission(key, decision, approved=decision == DECISION_ALWAYS_APPROVE)
    client.initialize()
    sid = client.new_session("/tmp")
    result = client.prompt(sid, "tool")
    assert result.text == expected
    count = store._conn.execute("SELECT count(*) FROM pending_actions").fetchone()[0]
    assert count == 0


def test_cancel_during_permission_answers_cancelled(client, store):
    client.initialize()
    sid = client.new_session("/tmp")
    out = {}

    def _prompt():
        out["result"] = client.prompt(sid, "tool")

    t = threading.Thread(target=_prompt, daemon=True)
    t.start()
    deadline = time.monotonic() + 5
    while not store.list_pending() and time.monotonic() < deadline:
        time.sleep(0.02)
    client.cancel(sid)
    t.join(timeout=5)
    assert out["result"].stop_reason == "cancelled"
    assert store.get_action(_only_action(store)).status == STATUS_DENIED


def test_unsupported_agent_request_gets_method_not_found(client):
    client.initialize()
    sid = client.new_session("/tmp")
    assert client.prompt(sid, "fs").text == "fs:-32601"


def test_protocol_version_mismatch_closes(store, bus, tmp_path):
    script = tmp_path / "old_agent.py"
    script.write_text(
        "import json,sys\n"
        "line=sys.stdin.readline(); m=json.loads(line)\n"
        "sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':m['id'],"
        "'result':{'protocolVersion':0}})+'\\n'); sys.stdout.flush()\n"
        "sys.stdin.read()\n"
    )
    client = ACPClient([sys.executable, str(script)], bus=bus, approval_store=store)
    with pytest.raises(ACPError):
        client.initialize()
    assert not client._conn.alive


def test_agent_exit_fails_pending_request(store, bus):
    client = ACPClient([sys.executable, "-c", "pass"], bus=bus, approval_store=store,
                       request_timeout=5.0)
    with pytest.raises(RuntimeError):
        client.initialize()
    client.close()


# -- policy-driven permissions ---------------------------------------------


def _policy_client(store, bus, context):
    from openjarvis.acp.policy import ACPPermissionPolicy

    return ACPClient(FAKE, bus=bus, approval_store=store, permission_timeout=5.0,
                     request_timeout=20.0,
                     permission_policy=ACPPermissionPolicy(enabled=True,
                                                           context=context))


def test_policy_auto_approves_a_read_without_parking(store, bus):
    with _policy_client(store, bus, "interactive") as client:
        client.initialize()
        session = client.new_session(".")
        result = client.prompt(session, "tool")
    assert result.text == "ran:allow"
    assert store.list_pending() == []
    assert store.get_permission("acp_tool_call:execute:Run `ls`") is None


def _park(store: ApprovalStore, status: str, seen: list) -> threading.Thread:
    """Resolve the first parked action with *status*, keeping it in *seen*."""

    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                seen.append(pending[0])
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.02)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


def test_policy_parks_a_destructive_call_at_the_high_tier(store, bus):
    from openjarvis.tools.approval_store import TIER_HIGH

    seen: list = []
    thread = _park(store, STATUS_APPROVED, seen)
    with _policy_client(store, bus, "interactive") as client:
        client.initialize()
        session = client.new_session(".")
        result = client.prompt(session, "rm")
    thread.join(5)
    assert result.text == "ran:allow"
    assert seen[0].tier == TIER_HIGH
    assert seen[0].payload["class"] == "destructive"


def test_a_bar_of_none_parks_a_read_at_its_own_tier(store, bus):
    from openjarvis.tools.approval_store import TIER_LOW

    seen: list = []
    thread = _park(store, STATUS_DENIED, seen)
    with _policy_client(store, bus, "headless") as client:
        client.initialize()
        session = client.new_session(".")
        result = client.prompt(session, "tool")
    thread.join(5)
    assert result.text == "refused:reject"
    assert seen[0].tier == TIER_LOW
