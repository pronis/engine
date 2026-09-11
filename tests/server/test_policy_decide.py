"""``POST /v1/policy/decide`` — the approval queue, opened to an outside agent.

Flag off (``security.policy_decide_endpoint``, the default) the endpoint does
not exist and the rest of the approval router is untouched; on, a proposed
tool call is classified by the rules ``shell_exec`` already uses and ruled on
against the bars in ``[security.approval_policy]``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_PENDING,
    TIER_HIGH,
    TIER_LOW,
    ApprovalStore,
)

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - the server extra is not installed
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")


def _config(*, enabled: bool, interactive="write", autonomous="read",
            headless="none") -> SimpleNamespace:
    policy = SimpleNamespace(
        enabled=True,
        interactive=interactive,
        autonomous=autonomous,
        headless=headless,
    )
    security = SimpleNamespace(
        policy_decide_endpoint=enabled, approval_policy=policy
    )
    return SimpleNamespace(security=security)


@pytest.fixture
def store(tmp_path):
    import openjarvis.server.approval_routes as ar

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    original = ar._store
    ar._store = store
    yield store
    ar._store = original
    store.close()


def _client(config) -> "TestClient":
    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.config = config
    return TestClient(app)


@pytest.fixture
def on(store):  # noqa: ARG001 — the store fixture injects itself
    return _client(_config(enabled=True))


# ---------------------------------------------------------------------------
# Flag off = upstream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [None, _config(enabled=False), _config(enabled="yes")],
    ids=["no-config", "false", "not-True"],
)
def test_flag_off_the_endpoint_does_not_exist(store, config):  # noqa: ARG001
    client = _client(config)
    decide = client.post("/v1/policy/decide", json={"tool": "bash",
                                                    "input": {"command": "ls"}})
    assert decide.status_code == 404
    assert client.get("/v1/approvals/whatever").status_code == 404


def test_flag_off_leaves_the_rest_of_the_router_alone(store):
    client = _client(None)
    action = store.queue_action(
        action_type="file_write", description="write", payload={},
        permission_key="file_write:x", tier=TIER_LOW,
    )
    pending = client.get("/v1/approvals/pending")
    assert pending.status_code == 200
    assert [a["id"] for a in pending.json()["actions"]] == [action.id]
    assert client.post(f"/v1/approvals/{action.id}/approve").status_code == 200
    assert store.get_action(action.id).status == STATUS_APPROVED


def test_flag_off_never_parks_anything(store):
    _client(_config(enabled=False)).post(
        "/v1/policy/decide", json={"tool": "bash", "input": {"command": "rm -rf /"}}
    )
    assert store.list_pending() == []


# ---------------------------------------------------------------------------
# Flag on — the verdicts
# ---------------------------------------------------------------------------


def test_under_the_bar_is_allowed_without_parking(on, store):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "ls -la"},
        "context": "interactive",
    }).json()
    assert body == {"decision": "allow", "class": "read"}
    assert store.list_pending() == []


def test_above_the_bar_parks_and_asks(on, store):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive", "agent": "omp-hai",
    }).json()
    assert body["decision"] == "ask"
    assert body["class"] == "destructive"
    assert body["reason"]
    action_id = body["approval"]["action_id"]
    assert body["approval"]["poll"] == f"/v1/approvals/{action_id}"

    action = store.get_action(action_id)
    assert action.status == STATUS_PENDING
    assert action.tier == TIER_HIGH
    assert action.permission_key == "agent_tool_call:bash:destructive"
    assert action.payload["agent"] == "omp-hai"
    assert action.payload["tool"] == "bash"
    assert action.payload["class"] == "destructive"
    assert action.payload["arguments"] == {"command": "rm -rf build"}


def test_the_default_context_is_the_acp_default(on):
    """No ``context`` means ``autonomous`` — read passes, write asks."""
    allowed = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "cat x"}}).json()
    asked = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "mkdir x"}}).json()
    assert allowed["decision"] == "allow"
    assert (asked["decision"], asked["class"]) == ("ask", "write")


def test_install_asks_even_under_the_highest_bar(store):
    client = _client(_config(enabled=True, headless="destructive"))
    body = client.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "pip install requests"},
        "context": "headless",
    }).json()
    assert (body["decision"], body["class"]) == ("ask", "install")


def test_a_tool_without_a_command_uses_the_tool_name_map(on):
    body = on.post("/v1/policy/decide", json={
        "tool": "file_delete", "input": {"path": "notes.md"},
        "context": "interactive",
    }).json()
    assert (body["decision"], body["class"]) == ("ask", "destructive")


# ---------------------------------------------------------------------------
# Remembered rules are honoured before anything is parked
# ---------------------------------------------------------------------------


def test_a_remembered_always_approve_allows_without_parking(on, store):
    store.set_permission(
        "agent_tool_call:bash", DECISION_ALWAYS_APPROVE, approved=True
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body == {"decision": "allow", "class": "destructive"}
    assert store.list_pending() == []


def test_a_remembered_always_deny_denies_without_parking(on, store):
    store.set_permission(
        "agent_tool_call:bash:destructive", DECISION_ALWAYS_DENY, approved=False
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body["decision"] == "deny"
    assert body["class"] == "destructive"
    assert "agent_tool_call:bash:destructive" in body["reason"]
    assert store.list_pending() == []


def test_a_remembered_rule_for_one_class_does_not_cover_another(on, store):
    store.set_permission(
        "agent_tool_call:bash:write", DECISION_ALWAYS_APPROVE, approved=True
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body["decision"] == "ask"


# ---------------------------------------------------------------------------
# Polling, and rejected requests
# ---------------------------------------------------------------------------


def test_the_poll_url_reports_the_answer(on):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    poll = body["approval"]["poll"]
    assert on.get(poll).json()["status"] == STATUS_PENDING
    on.post(f"{poll}/approve")
    assert on.get(poll).json()["status"] == STATUS_APPROVED
    assert on.get("/v1/approvals/nosuchaction").status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"tool": "  "},
        {"tool": "bash", "input": "rm -rf build"},
        {"tool": "bash", "input": {"command": "ls"}, "context": "sideways"},
    ],
    ids=["no-tool", "blank-tool", "input-not-an-object", "unknown-context"],
)
def test_a_malformed_proposal_is_refused(on, store, payload):
    assert on.post("/v1/policy/decide", json=payload).status_code == 422
    assert store.list_pending() == []
