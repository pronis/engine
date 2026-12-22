"""Tests for the proactive-agent approval queue API routes."""

from __future__ import annotations

import pytest

from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    TIER_HIGH,
    TIER_LOW,
    TIER_MEDIUM,
    ApprovalStore,
)

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def approval_store(tmp_path):
    """A fresh ApprovalStore backed by a temp DB, injected into the routes module."""
    import openjarvis.server.approval_routes as ar

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    original = ar._store
    ar._store = store
    yield store
    ar._store = original
    store.close()


@pytest.fixture
def client(approval_store):  # noqa: ARG001 — triggers store injection as a side-effect
    """TestClient with the approval router mounted on a minimal FastAPI app."""
    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _queue(store: ApprovalStore, **kwargs) -> str:
    """Helper — queue an action and return its id."""
    defaults = dict(
        action_type="file_write",
        description="Write a report to ~/Desktop/report.txt",
        payload={"path": "~/Desktop/report.txt", "size_kb": 12},
        permission_key="file_write:path:~/Desktop",
        tier=TIER_MEDIUM,
    )
    defaults.update(kwargs)
    action = store.queue_action(**defaults)
    return action.id


def _expire(store: ApprovalStore, action_id: str) -> None:
    """Force an action's expires_at into the past so list_pending skips it."""
    store._conn.execute(
        "UPDATE pending_actions SET expires_at = ? WHERE id = ?",
        ("2000-01-01T00:00:00+00:00", action_id),
    )
    store._conn.commit()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
class TestListPendingApprovals:
    def test_empty_queue(self, client):
        resp = client.get("/v1/approvals/pending")
        assert resp.status_code == 200
        body = resp.json()
        assert body["actions"] == []
        assert body["count"] == 0

    def test_returns_queued_items(self, client, approval_store):
        _queue(approval_store)
        resp = client.get("/v1/approvals/pending")
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert len(body["actions"]) == 1

    def test_returns_multiple_items(self, client, approval_store):
        _queue(approval_store, action_type="email_send", description="Send digest")
        _queue(approval_store, action_type="file_delete", description="Delete temps")
        resp = client.get("/v1/approvals/pending")
        assert resp.json()["count"] == 2

    def test_response_shape(self, client, approval_store):
        _queue(
            approval_store,
            action_type="sms_send",
            description="Reply to Alice",
            payload={"to": "+15550001234", "body": "On my way"},
            tier=TIER_HIGH,
        )
        resp = client.get("/v1/approvals/pending")
        action = resp.json()["actions"][0]

        required_fields = {
            "id",
            "action_type",
            "description",
            "payload",
            "permission_key",
            "tier",
            "status",
            "created_at",
            "expires_at",
        }
        assert required_fields.issubset(action.keys()), (
            f"Missing fields: {required_fields - action.keys()}"
        )

    def test_payload_is_dict_not_string(self, client, approval_store):
        """The route must deserialize payload — not return the raw JSON string."""
        _queue(approval_store, payload={"key": "value", "nested": {"x": 1}})
        action = client.get("/v1/approvals/pending").json()["actions"][0]
        assert isinstance(action["payload"], dict), (
            f"Expected dict, got {type(action['payload'])}"
        )
        assert action["payload"]["key"] == "value"

    def test_correct_field_values(self, client, approval_store):
        _queue(
            approval_store,
            action_type="calendar_create",
            description="Create meeting event",
            tier=TIER_LOW,
        )
        action = client.get("/v1/approvals/pending").json()["actions"][0]
        assert action["action_type"] == "calendar_create"
        assert action["description"] == "Create meeting event"
        assert action["tier"] == TIER_LOW
        assert action["status"] == STATUS_PENDING

    def test_does_not_return_approved_actions(self, client, approval_store):
        action_id = _queue(approval_store)
        approval_store.update_status(action_id, STATUS_APPROVED)
        resp = client.get("/v1/approvals/pending")
        assert resp.json()["count"] == 0

    def test_does_not_return_denied_actions(self, client, approval_store):
        action_id = _queue(approval_store)
        approval_store.update_status(action_id, STATUS_DENIED)
        resp = client.get("/v1/approvals/pending")
        assert resp.json()["count"] == 0

    def test_auto_expires_stale_actions(self, client, approval_store):
        """GET /pending must expire past-TTL items and exclude them."""
        action_id = _queue(approval_store)
        _expire(approval_store, action_id)
        resp = client.get("/v1/approvals/pending")
        assert resp.json()["count"] == 0

    def test_stale_expired_mixes_with_live(self, client, approval_store):
        """Only expired items are excluded; live items still appear."""
        stale_id = _queue(approval_store, description="Stale action")
        _queue(approval_store, description="Live action")
        _expire(approval_store, stale_id)
        resp = client.get("/v1/approvals/pending")
        body = resp.json()
        assert body["count"] == 1
        assert body["actions"][0]["description"] == "Live action"

    def test_timestamps_are_strings(self, client, approval_store):
        _queue(approval_store)
        action = client.get("/v1/approvals/pending").json()["actions"][0]
        assert isinstance(action["created_at"], str)
        assert isinstance(action["expires_at"], str)


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
class TestApproveAction:
    def test_model_consent_rejects_standing_approval(self, approval_store):
        client = _as_principal("cockpit", ["cockpit"])
        action_id = _queue(approval_store, action_type="tool_call",
                           payload={"tool": "send_to_model", "taint": "secret"},
                           permission_key="tool_call:send_to_model#taint")
        response = client.post(
            f"/v1/approvals/{action_id}/approve", json={"always": True},
        )
        assert response.status_code == 422
        assert approval_store.get_action(action_id).status == STATUS_PENDING
        assert approval_store.get_permission("tool_call:send_to_model#taint") is None
        assert client.post(f"/v1/approvals/{action_id}/approve").status_code == 200

    @pytest.mark.parametrize("verb", ["approve", "deny"])
    def test_expired_model_consent_is_final(self, approval_store, verb):
        client = _as_principal("cockpit", ["cockpit"])
        action_id = _queue(approval_store, action_type="tool_call",
                           payload={"tool": "send_to_model", "taint": "secret"},
                           permission_key="tool_call:send_to_model#taint")
        approval_store.update_status(action_id, "expired")
        assert client.post(f"/v1/approvals/{action_id}/{verb}").status_code == 409
        assert approval_store.get_action(action_id).status == "expired"

    def test_approve_returns_200(self, client, approval_store):
        action_id = _queue(approval_store)
        resp = client.post(f"/v1/approvals/{action_id}/approve")
        assert resp.status_code == 200

    def test_approve_response_body(self, client, approval_store):
        action_id = _queue(approval_store)
        body = client.post(f"/v1/approvals/{action_id}/approve").json()
        assert body["status"] == "approved"
        assert body["id"] == action_id

    def test_approve_updates_db_status(self, client, approval_store):
        action_id = _queue(approval_store)
        client.post(f"/v1/approvals/{action_id}/approve")
        action = approval_store.get_action(action_id)
        assert action is not None
        assert action.status == STATUS_APPROVED

    def test_approve_removes_from_pending_list(self, client, approval_store):
        action_id = _queue(approval_store)
        client.post(f"/v1/approvals/{action_id}/approve")
        resp = client.get("/v1/approvals/pending")
        ids = [a["id"] for a in resp.json()["actions"]]
        assert action_id not in ids

    def test_approve_nonexistent_returns_404(self, client):
        resp = client.post("/v1/approvals/doesnotexist/approve")
        assert resp.status_code == 404

    def test_approve_only_removes_target(self, client, approval_store):
        """Approving one action must leave others untouched."""
        id_a = _queue(approval_store, description="Action A")
        id_b = _queue(approval_store, description="Action B")
        client.post(f"/v1/approvals/{id_a}/approve")
        resp = client.get("/v1/approvals/pending")
        body = resp.json()
        assert body["count"] == 1
        assert body["actions"][0]["id"] == id_b


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
class TestDenyAction:
    def test_deny_returns_200(self, client, approval_store):
        action_id = _queue(approval_store)
        resp = client.post(f"/v1/approvals/{action_id}/deny")
        assert resp.status_code == 200

    def test_deny_response_body(self, client, approval_store):
        action_id = _queue(approval_store)
        body = client.post(f"/v1/approvals/{action_id}/deny").json()
        assert body["status"] == "denied"
        assert body["id"] == action_id

    def test_deny_updates_db_status(self, client, approval_store):
        action_id = _queue(approval_store)
        client.post(f"/v1/approvals/{action_id}/deny")
        action = approval_store.get_action(action_id)
        assert action is not None
        assert action.status == STATUS_DENIED

    def test_deny_removes_from_pending_list(self, client, approval_store):
        action_id = _queue(approval_store)
        client.post(f"/v1/approvals/{action_id}/deny")
        resp = client.get("/v1/approvals/pending")
        ids = [a["id"] for a in resp.json()["actions"]]
        assert action_id not in ids

    def test_deny_nonexistent_returns_404(self, client):
        resp = client.post("/v1/approvals/doesnotexist/deny")
        assert resp.status_code == 404

    def test_deny_only_removes_target(self, client, approval_store):
        id_a = _queue(approval_store, description="Action A")
        id_b = _queue(approval_store, description="Action B")
        client.post(f"/v1/approvals/{id_a}/deny")
        resp = client.get("/v1/approvals/pending")
        body = resp.json()
        assert body["count"] == 1
        assert body["actions"][0]["id"] == id_b


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
class TestApprovalStoreIntegration:
    """End-to-end scenarios: queue → inspect → decide."""

    def test_full_approve_flow(self, client, approval_store):
        """Queue an action, verify it appears, approve it, verify it's gone."""
        action_id = _queue(
            approval_store,
            action_type="email_delete",
            description="Delete promotional email from newsletters@company.com",
            payload={"message_id": "abc123", "subject": "Weekly promo"},
            tier=TIER_HIGH,
        )

        # Should appear in pending
        pending = client.get("/v1/approvals/pending").json()
        assert pending["count"] == 1
        assert pending["actions"][0]["id"] == action_id

        # Approve it
        resp = client.post(f"/v1/approvals/{action_id}/approve")
        assert resp.status_code == 200

        # Should be gone from pending
        assert client.get("/v1/approvals/pending").json()["count"] == 0

        # Status in DB should be approved
        assert approval_store.get_action(action_id).status == STATUS_APPROVED

    def test_full_deny_flow(self, client, approval_store):
        action_id = _queue(
            approval_store,
            action_type="file_delete",
            description="Delete ~/Documents/report.pdf",
            tier=TIER_HIGH,
        )

        assert client.get("/v1/approvals/pending").json()["count"] == 1

        resp = client.post(f"/v1/approvals/{action_id}/deny")
        assert resp.status_code == 200

        assert client.get("/v1/approvals/pending").json()["count"] == 0
        assert approval_store.get_action(action_id).status == STATUS_DENIED

    def test_mixed_queue_approve_one_deny_one(self, client, approval_store):
        id_a = _queue(approval_store, description="Send email")
        id_b = _queue(approval_store, description="Delete file")
        id_c = _queue(approval_store, description="Create calendar event")

        assert client.get("/v1/approvals/pending").json()["count"] == 3

        client.post(f"/v1/approvals/{id_a}/approve")
        client.post(f"/v1/approvals/{id_b}/deny")

        pending = client.get("/v1/approvals/pending").json()
        assert pending["count"] == 1
        assert pending["actions"][0]["id"] == id_c

        assert approval_store.get_action(id_a).status == STATUS_APPROVED
        assert approval_store.get_action(id_b).status == STATUS_DENIED
        assert approval_store.get_action(id_c).status == STATUS_PENDING

    def test_empty_payload_handled(self, client, approval_store):
        """Actions with empty payloads should serialize cleanly."""
        _queue(approval_store, payload={})
        action = client.get("/v1/approvals/pending").json()["actions"][0]
        assert isinstance(action["payload"], dict)
        assert action["payload"] == {}

    def test_nested_payload_preserved(self, client, approval_store):
        payload = {
            "email": {"to": "user@example.com", "subject": "Hello"},
            "metadata": {"priority": 1, "tags": ["newsletter", "promo"]},
        }
        _queue(approval_store, payload=payload)
        action = client.get("/v1/approvals/pending").json()["actions"][0]
        assert action["payload"]["email"]["to"] == "user@example.com"
        assert action["payload"]["metadata"]["tags"] == ["newsletter", "promo"]

    def test_all_tiers_accepted(self, client, approval_store):
        for tier in ["trivial", "low", "medium", "high"]:
            _queue(approval_store, tier=tier, description=f"{tier} action")
        resp = client.get("/v1/approvals/pending")
        tiers = {a["tier"] for a in resp.json()["actions"]}
        assert tiers == {"trivial", "low", "medium", "high"}


# ---------------------------------------------------------------------------
# An always-ask call is approved only by a principal the owner named
# ---------------------------------------------------------------------------


def _as_principal(principal, approvers):
    """A client whose requests carry *principal*, as AuthMiddleware records it."""
    from types import SimpleNamespace

    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(
        security=SimpleNamespace(always_ask_approvers=approvers)
    )

    @app.middleware("http")
    async def _principal(request, call_next):
        request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


def _tool_call(store, tool):
    return _queue(
        store,
        action_type="tool_call",
        description=f"Allow execution of tool '{tool}' with args {{}}?",
        payload={"tool": tool, "arguments": "{}"},
        permission_key=f"tool_call:{tool}",
        tier=TIER_HIGH,
    )


@pytest.mark.parametrize(
    "principal, approvers, code",
    [
        ("surface", ["surface", "cockpit"], 200),
        ("evals", ["surface", "cockpit"], 403),  # a test turn approving itself
        ("surface", [], 403),  # empty is nobody, never everybody
    ],
)
def test_an_always_ask_call_needs_a_named_approver(
    approval_store, principal, approvers, code
):
    action_id = _tool_call(approval_store, "research_private")
    response = _as_principal(principal, approvers).post(
        f"/v1/approvals/{action_id}/approve"
    )
    assert response.status_code == code
    want = STATUS_APPROVED if code == 200 else STATUS_PENDING
    assert approval_store.get_action(action_id).status == want


@pytest.mark.parametrize("principal,approvers,code", [
    ("cockpit", ["cockpit"], 200),
    ("surface", ["cockpit"], 403),
    ("gateway", ["cockpit"], 403),
    ("cockpit", [], 403),
    ("surface", "cockpit,surface", 403),  # malformed scalar is not an allowlist
    (None, ["cockpit"], 403),
])
def test_model_consent_needs_a_named_approver(
    approval_store, principal, approvers, code,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.approval_routes import router
    from openjarvis.server.auth_middleware import AuthMiddleware

    app = FastAPI()
    app.state.config = JarvisConfig()
    app.state.config.security.always_ask_approvers = approvers
    app.include_router(router)
    tokens = {name: f"test-{name}" for name in ("cockpit", "surface", "gateway")}
    if principal:
        app.add_middleware(AuthMiddleware, tokens=tokens)
    headers = {"Authorization": f"Bearer {tokens[principal]}"} if principal else {}
    action_id = _tool_call(approval_store, "send_to_model")
    client = TestClient(app)
    response = client.post(f"/v1/approvals/{action_id}/approve", headers=headers)
    assert response.status_code == code
    assert approval_store.get_action(action_id).status == (
        STATUS_APPROVED if code == 200 else STATUS_PENDING
    )
    if code == 403:
        denial = client.post(f"/v1/approvals/{action_id}/deny", headers=headers)
        assert denial.is_success


@pytest.mark.parametrize("before_deadline", [False, True])
def test_model_card_uses_gate_deadline_not_poll_time(
    approval_store, monkeypatch, before_deadline,
):
    from datetime import datetime, timedelta, timezone

    from openjarvis.core.config import SecurityConfig
    from openjarvis.security.approval_gate import ApprovalGate
    from openjarvis.tools import approval_store as ledger

    started = datetime(2030, 1, 1, tzinfo=timezone.utc)

    class Clock:
        reading = started

        @classmethod
        def now(cls, tz):
            return cls.reading

    monkeypatch.setattr(ledger, "datetime", Clock)
    observed = {}
    queue = approval_store.queue_action
    client = _as_principal("cockpit", ["cockpit"])

    def queue_and_answer(*args, **kwargs):
        action = queue(*args, **kwargs)
        observed["expires_at"] = action.expires_at
        Clock.reading = started + timedelta(seconds=1 if before_deadline else 3)
        response = client.post(f"/v1/approvals/{action.id}/approve")
        observed["status"] = response.status_code
        # Either way, the gate only sees the result after its wall-clock deadline.
        Clock.reading = started + timedelta(seconds=4)
        observed["row"] = approval_store.get_action(action.id).status
        return action

    monkeypatch.setattr(approval_store, "queue_action", queue_and_answer)
    prompt = "Allow execution of tool 'send_to_model' with args {}? [taint: secret]"
    gate = ApprovalGate(
        store=approval_store, timeout=2,
        security=SecurityConfig(
            enforce_tool_confirmation=True, always_ask_approvers=["cockpit"],
        ),
    )
    result = gate.confirm_result(prompt)
    assert observed["status"] == (200 if before_deadline else 409)
    expires_at = datetime.fromisoformat(observed["expires_at"])
    assert expires_at == started + timedelta(seconds=2)
    assert result == observed["row"] == ("approved" if before_deadline else "expired")


@pytest.mark.parametrize("status", [STATUS_PENDING, STATUS_APPROVED])
def test_duplicate_approval_id_preserves_existing_action(
    approval_store, monkeypatch, status,
):
    import sqlite3
    from types import SimpleNamespace

    from openjarvis.tools import approval_store as ledger

    original_id = _tool_call(approval_store, "send_to_model")
    if status == STATUS_APPROVED:
        assert approval_store.resolve_pending(original_id, STATUS_APPROVED)
    original = approval_store.get_action(original_id)
    assert original is not None and original.status == status
    monkeypatch.setattr(ledger.uuid, "uuid4", lambda: SimpleNamespace(hex=original_id))

    with pytest.raises(sqlite3.IntegrityError):
        _tool_call(approval_store, "shell_exec")
    assert approval_store.get_action(original_id) == original


def test_interrupt_during_approval_id_collision_does_not_retire_original(
    approval_store, monkeypatch,
):
    from types import SimpleNamespace

    from openjarvis.core.config import SecurityConfig
    from openjarvis.security.approval_gate import ApprovalGate
    from openjarvis.tools import approval_store as ledger

    original_id = _tool_call(approval_store, "send_to_model")
    original = approval_store.get_action(original_id)
    assert original is not None and original.status == STATUS_PENDING
    monkeypatch.setattr(ledger.uuid, "uuid4", lambda: SimpleNamespace(hex=original_id))
    connection = approval_store._conn

    class InterruptingConnection:
        def __getattr__(self, name):
            return getattr(connection, name)

        def __enter__(self):
            return connection.__enter__()

        def __exit__(self, *exc):
            return connection.__exit__(*exc)

        def execute(self, sql, params=()):
            if "INTO pending_actions" in sql:
                try:
                    connection.execute(sql, params)
                finally:
                    raise KeyboardInterrupt
            return connection.execute(sql, params)

    monkeypatch.setattr(approval_store, "_conn", InterruptingConnection())
    gate = ApprovalGate(
        store=approval_store, security=SecurityConfig(
            enforce_tool_confirmation=True, always_ask_approvers=["cockpit"],
        ),
    )
    prompt = "Allow execution of tool 'send_to_model' with args {}? [taint: secret]"
    with pytest.raises(KeyboardInterrupt):
        gate.confirm(prompt)
    assert approval_store.get_action(original_id) == original


@pytest.mark.parametrize("interrupt_at", ["publish", "lock_exit", "wait"])
def test_interrupt_expires_pending_model_card_and_rejects_late_reply(
    approval_store, monkeypatch, interrupt_at,
):
    from openjarvis.core.config import SecurityConfig
    from openjarvis.core.events import EventBus, EventType
    from openjarvis.security import approval_gate

    unrelated = _tool_call(approval_store, "shell_exec")
    ids = []

    def interrupt():
        action, = [a for a in approval_store.list_pending() if a.model_consent]
        ids.append(action.id)
        raise KeyboardInterrupt

    if interrupt_at == "publish":
        def publish(event_type, _):
            if event_type == EventType.APPROVAL_REQUESTED:
                interrupt()

        monkeypatch.setattr(approval_store, "_publish", publish)
    elif interrupt_at == "lock_exit":
        lock = approval_store._lock
        bus = EventBus()
        published = False

        def arm_on_published_request(_event):
            nonlocal published
            published = True

        class InterruptOnLockExit:
            def __enter__(self):
                return lock.__enter__()

            def __exit__(self, *exc):
                nonlocal published
                lock.__exit__(*exc)
                if published and exc[0] is None:
                    published = False
                    assert not approval_store._conn.in_transaction
                    interrupt()

        bus.subscribe(EventType.APPROVAL_REQUESTED, arm_on_published_request)
        monkeypatch.setattr(approval_store, "bus", bus)
        monkeypatch.setattr(approval_store, "_lock", InterruptOnLockExit())
    else:
        # Replace this module's clock only, not time.sleep in other threads.
        from types import SimpleNamespace

        monkeypatch.setattr(approval_gate, "time", SimpleNamespace(
            monotonic=approval_gate.time.monotonic, sleep=lambda _: interrupt(),
        ))
    gate = approval_gate.ApprovalGate(
        store=approval_store, timeout=600,
        security=SecurityConfig(
            enforce_tool_confirmation=True, always_ask_approvers=["cockpit"],
        ),
    )
    prompt = "Allow execution of tool 'send_to_model' with args {}? [taint: secret]"
    with pytest.raises(KeyboardInterrupt):
        gate.confirm(prompt)
    action_id, = ids
    assert [a.id for a in approval_store.list_pending()] == [unrelated]
    expired = approval_store.get_action(action_id)
    assert expired is not None and expired.status == STATUS_EXPIRED
    client = _as_principal("cockpit", ["cockpit"])
    assert client.post(f"/v1/approvals/{action_id}/approve").status_code == 409
    assert approval_store.get_action(action_id) == expired


def test_generic_approval_writer_cannot_answer_a_model_consent_card(approval_store):
    from openjarvis.tools.proactive_tools import (
        RecordDecisionTool,
        parse_approval_response,
    )

    action_id = _tool_call(approval_store, "send_to_model")
    approval_store.update_status(action_id, STATUS_APPROVED)
    assert approval_store.get_action(action_id).status == STATUS_PENDING
    result = RecordDecisionTool(store=approval_store).execute(
        action_id=action_id, approved=True, remember=True,
    )
    assert not result.success
    assert not parse_approval_response(f"{action_id} yes always", store=approval_store)
    assert approval_store.get_permission("tool_call:send_to_model") is None


def test_anyone_may_still_deny_an_always_ask_call(approval_store):
    action_id = _tool_call(approval_store, "research_private")
    client = _as_principal("evals", ["surface"])
    response = client.post(f"/v1/approvals/{action_id}/deny")
    assert response.status_code == 200
    assert approval_store.get_action(action_id).status == STATUS_DENIED


def test_an_ordinary_call_is_answered_as_before(approval_store):
    action_id = _tool_call(approval_store, "shell_exec")
    response = _as_principal("evals", []).post(f"/v1/approvals/{action_id}/approve")
    assert response.status_code == 200
