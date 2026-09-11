"""REST endpoints for the proactive-agent approval queue.

``POST /v1/policy/decide`` (``security.policy_decide_endpoint``, default off =
upstream) opens the same queue to an agent that runs outside this process: a
coding agent's pre-tool hook describes one proposed call and is answered
``allow`` / ``deny`` / ``ask`` by the policy already in the tree — no second
classifier, no second escalation rule. ``ask`` parks a ``PendingAction``
exactly as the ACP bridge does and returns its id; the caller polls
``GET /v1/approvals/<id>`` rather than the endpoint blocking on an answer.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional

from openjarvis.acp.policy import classify_request, tier_for
from openjarvis.security.approval_policy import (
    AUTONOMOUS,
    CONTEXTS,
    auto_approved,
    classify_tool_call,
)
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    ApprovalStore,
    PendingAction,
)

try:
    from fastapi import APIRouter, Body, HTTPException, Request
except ImportError:
    raise ImportError("fastapi is required for approval routes")

logger = logging.getLogger(__name__)

router = APIRouter()

# Singleton that shares the same DB file as ProactiveAgent (WAL mode is safe)
_store: Optional[ApprovalStore] = None


def _get_store() -> ApprovalStore:
    global _store
    if _store is None:
        from openjarvis.tools.proactive_tools import get_store

        _store = get_store()
    return _store


def _serialize(action: PendingAction) -> Dict[str, Any]:
    return {
        "id": action.id,
        "action_type": action.action_type,
        "description": action.description,
        "payload": action.payload,
        "permission_key": action.permission_key,
        "tier": action.tier,
        "status": action.status,
        "created_at": action.created_at,
        "expires_at": action.expires_at,
    }


@router.get("/v1/approvals/pending")
async def list_pending_approvals() -> Dict[str, Any]:
    store = _get_store()
    store.expire_stale()
    actions = store.list_pending()
    return {"actions": [_serialize(a) for a in actions], "count": len(actions)}


@router.post("/v1/approvals/{action_id}/approve")
async def approve_action(
    action_id: str, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """Approve once; ``{"always": true}`` also remembers the tool as allowed.

    The gate reads permission_memory on every call, so the rule applies to
    the next call without a restart.
    """
    store = _get_store()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    always = bool(body and body.get("always"))
    if always:
        store.set_permission(
            action.permission_key, DECISION_ALWAYS_APPROVE, approved=True
        )
    store.update_status(action_id, STATUS_APPROVED)
    logger.info("Action %s approved via UI (always=%s)", action_id, always)
    return {"status": "approved", "id": action_id, "always": always}


@router.post("/v1/approvals/{action_id}/deny")
async def deny_action(action_id: str) -> Dict[str, Any]:
    store = _get_store()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    store.update_status(action_id, STATUS_DENIED)
    logger.info("Action %s denied via UI", action_id)
    return {"status": "denied", "id": action_id}


# ---------------------------------------------------------------------------
# POST /v1/policy/decide — the queue, opened to an agent outside this process
# ---------------------------------------------------------------------------

#: Action type of a parked external-agent call, and the root of its keys.
POLICY_ACTION_TYPE = "agent_tool_call"

_OFF_DETAIL = (
    "Not found — set [security] policy_decide_endpoint = true to enable "
    "the external-agent policy endpoint."
)


def _endpoint_enabled(request: Request) -> bool:
    """Whether ``security.policy_decide_endpoint`` is really on for this app.

    A router mounted without a ``JarvisConfig`` on ``app.state`` — a test app,
    or an embedder that never loaded one — is off, which is upstream.
    """
    config = getattr(request.app.state, "config", None)
    security = getattr(config, "security", None)
    return getattr(security, "policy_decide_endpoint", False) is True


def _require_enabled(request: Request) -> None:
    if not _endpoint_enabled(request):
        raise HTTPException(status_code=404, detail=_OFF_DETAIL)


def classify_proposal(tool: str, tool_input: Any) -> str:
    """Class of one proposed call from an external agent.

    An external agent does not name its shell tool ``shell_exec`` — omp calls
    it ``bash`` — so a call carrying a ``command`` is judged by that command,
    through the same ``classify_request`` the ACP bridge uses for an
    ``execute`` request. Anything else falls back to the tool-name map.
    """
    command = tool_input.get("command") if isinstance(tool_input, Mapping) else None
    if isinstance(command, str) and command.strip():
        return classify_request(
            {"toolCall": {"kind": "execute", "rawInput": tool_input}}
        )
    return classify_tool_call(tool, tool_input)


@router.get("/v1/approvals/{action_id}")
async def get_approval(request: Request, action_id: str) -> Dict[str, Any]:
    """How one parked request was answered — what a ``decide`` caller polls."""
    _require_enabled(request)
    store = _get_store()
    store.expire_stale()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    return _serialize(action)


@router.post("/v1/policy/decide")
async def decide_tool_call(
    request: Request, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """Classify one proposed tool call and rule on it.

    ``{"tool": ..., "input": {...}, "context": ..., "agent": ...}`` in;
    ``allow`` / ``deny`` / ``ask`` out. Nothing blocks here: above the bar the
    call parks and the caller polls ``GET /v1/approvals/<id>``.
    """
    _require_enabled(request)
    body = body or {}
    tool = str(body.get("tool") or "").strip()
    if not tool:
        raise HTTPException(status_code=422, detail="`tool` is required")
    tool_input = body.get("input")
    if tool_input is not None and not isinstance(tool_input, dict):
        raise HTTPException(status_code=422, detail="`input` must be an object")
    context = str(body.get("context") or AUTONOMOUS)
    if context not in CONTEXTS:
        raise HTTPException(
            status_code=422,
            detail=f"`context` must be one of {', '.join(CONTEXTS)}",
        )
    agent = str(body.get("agent") or "")

    cls = classify_proposal(tool, tool_input or {})
    policy = getattr(request.app.state.config.security, "approval_policy", None)
    if auto_approved(policy, context, cls):
        return {"decision": "allow", "class": cls}

    # Coarse then fine, as the ACP bridge checks them: an "always" answered on
    # `bash` covers every class of bash call, one answered on `bash:read` only
    # the reads.
    coarse_key = f"{POLICY_ACTION_TYPE}:{tool}"
    fine_key = f"{coarse_key}:{cls}"
    store = _get_store()
    for key in (coarse_key, fine_key):
        rule = store.get_permission(key)
        if rule is None:
            continue
        if rule.decision == DECISION_ALWAYS_APPROVE:
            return {"decision": "allow", "class": cls}
        if rule.decision == DECISION_ALWAYS_DENY:
            return {
                "decision": "deny",
                "class": cls,
                "reason": f"a remembered rule denies {key}",
            }

    reason = f"{cls} is above the {context} bar"
    action = store.queue_action(
        action_type=POLICY_ACTION_TYPE,
        description=f"{agent or 'an external agent'} asks to run {tool}",
        payload={
            "agent": agent,
            "tool": tool,
            "arguments": tool_input,
            "class": cls,
            "context": context,
        },
        permission_key=fine_key,
        tier=tier_for(cls),
        ttl_hours=1,
    )
    logger.info("policy/decide parked %s (%s) for %r as %s",
                tool, cls, agent or "an external agent", action.id)
    return {
        "decision": "ask",
        "class": cls,
        "reason": reason,
        "approval": {
            "action_id": action.id,
            "poll": f"/v1/approvals/{action.id}",
        },
    }


__all__ = ["POLICY_ACTION_TYPE", "classify_proposal", "router"]
