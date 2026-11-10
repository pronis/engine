"""``POST /v1/approvals`` — a permission prompt another agent already asks, relayed.

Claude Code decides for itself what to ask its owner; this queue only carries
the question to wherever the owner is. So nothing here is classified, the row
is attributed to the authenticated caller, and that caller may withdraw its
row but never answer it — an agent that could approve its own prompt would not
be asking anyone.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.tools.approval_store import (
    STATUS_DENIED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    ApprovalStore,
)

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - the server extra is not installed
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")

AGENT = "claude-code"
OWNER = "surface"
PROMPT = {"tool": "Bash", "input": {"command": "touch hello.txt"}}


@pytest.fixture
def store(tmp_path):
    import openjarvis.server.approval_routes as ar

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    original = ar._store
    ar._store = store
    yield store
    ar._store = original
    store.close()


def _as(principal, *, enabled=True) -> "TestClient":
    """A client whose requests carry *principal*, as AuthMiddleware records it."""
    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    # Bars that would allow everything: a relayed prompt must park regardless.
    policy = SimpleNamespace(
        enabled=True, interactive="destructive", autonomous="destructive",
        headless="destructive",
    )
    app.state.config = SimpleNamespace(
        security=SimpleNamespace(policy_decide_endpoint=enabled, approval_policy=policy)
    )

    @app.middleware("http")
    async def _principal(request, call_next):
        if principal:
            request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


def _park(store) -> str:  # noqa: ARG001 — the store fixture injects itself
    response = _as(AGENT).post("/v1/approvals", json=PROMPT)
    assert response.status_code == 200, response.text
    return response.json()["action_id"]


def test_flag_off_the_relay_does_not_exist(store):  # noqa: ARG001
    response = _as(AGENT, enabled=False).post("/v1/approvals", json=PROMPT)
    assert response.status_code == 404


def test_an_unattributed_prompt_is_refused(store):
    assert _as(None).post("/v1/approvals", json=PROMPT).status_code == 403
    assert store.list_pending() == []


def test_a_prompt_parks_under_its_caller_whatever_the_body_claims(store):
    response = _as(AGENT).post("/v1/approvals", json={**PROMPT, "agent": "cockpit"})
    body = response.json()
    assert body["poll"] == f"/v1/approvals/{body['action_id']}"
    action = store.get_action(body["action_id"])
    assert action.status == STATUS_PENDING
    assert action.action_type == "agent_permission_prompt"
    assert action.payload == {"agent": AGENT, "tool": "Bash",
                              "arguments": {"command": "touch hello.txt"}}


def test_a_preview_rides_on_the_row_capped_and_only_as_text(store):
    from openjarvis.server.approval_routes import PREVIEW_MAX

    def park(preview) -> dict:
        body = {**PROMPT, "preview": preview}
        action_id = _as(AGENT).post("/v1/approvals", json=body).json()["action_id"]
        return store.get_action(action_id).payload

    assert park("  To: Nel\nhello  ")["preview"] == "To: Nel\nhello"
    assert len(park("x" * (PREVIEW_MAX + 9))["preview"]) == PREVIEW_MAX
    for junk in ({"to": "Nel"}, "   ", 7):
        assert "preview" not in park(junk)


def test_the_agent_cannot_answer_its_own_prompt(store):
    action_id = _park(store)
    agent = _as(AGENT)
    assert agent.post(f"/v1/approvals/{action_id}/approve").status_code == 403
    assert agent.post(f"/v1/approvals/{action_id}/deny").status_code == 403
    assert store.get_action(action_id).status == STATUS_PENDING


def test_the_owner_denies_with_a_message_the_agent_reads_back(store):
    action_id = _park(store)
    denied = _as(OWNER).post(f"/v1/approvals/{action_id}/deny",
                             json={"message": "  use mkdir instead  "})
    assert denied.json()["message"] == "use mkdir instead"
    polled = _as(AGENT).get(f"/v1/approvals/{action_id}").json()
    assert polled["status"] == STATUS_DENIED
    assert polled["payload"]["message"] == "use mkdir instead"


def test_a_relayed_prompt_cannot_be_always_allowed(store):
    action_id = _park(store)
    response = _as(OWNER).post(
        f"/v1/approvals/{action_id}/approve", json={"always": True}
    )
    assert response.status_code == 422
    assert store.get_action(action_id).status == STATUS_PENDING
    assert store.list_permissions() == []


def test_only_the_agent_withdraws_and_only_a_pending_row(store):
    action_id = _park(store)
    withdraw = f"/v1/approvals/{action_id}/withdraw"
    assert _as(OWNER).post(withdraw).status_code == 403
    assert _as(AGENT).post(withdraw).json()["status"] == STATUS_EXPIRED
    assert store.list_pending() == []

    answered = _park(store)
    _as(OWNER).post(f"/v1/approvals/{answered}/deny")
    late = _as(AGENT).post(f"/v1/approvals/{answered}/withdraw")
    assert late.json()["status"] == STATUS_DENIED
