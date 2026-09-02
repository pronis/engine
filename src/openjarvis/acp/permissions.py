"""``session/request_permission`` → ``ApprovalStore`` — the R1 gate for hands.

An ACP agent asking permission parks as a ``PendingAction`` exactly like a
gated tool call under ``security.enforce_tool_confirmation``: the request
blocks until ``/v1/approvals`` (or a remembered rule) resolves it, and no
decision before the timeout is a rejection. The core stays the only broker:
the agent is only ever answered ``allow_once``/``reject_once``, never an
``*_always`` option that would move the memory out of the store.

Permission keys, checked coarse then fine::

    acp_tool_call:<kind>            e.g. acp_tool_call:read
    acp_tool_call:<kind>:<title>    e.g. acp_tool_call:execute:Run `ls`

``POST /v1/approvals/{id}/approve {"always": true}`` remembers the fine key.

With an :class:`~openjarvis.acp.policy.ACPPermissionPolicy` the tier the
request parks at follows its class, and a class at or under the context's bar
is answered ``allow_once`` without parking at all; without one every request
parks at ``high``, which is patch #8's behaviour unchanged.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Dict, List, Optional

from openjarvis.acp.policy import ACPPermissionPolicy
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    TIER_HIGH,
    ApprovalStore,
)

logger = logging.getLogger(__name__)

ACTION_TYPE = "acp_tool_call"
DEFAULT_TIMEOUT_SECONDS = 600.0

_ALLOW_KINDS = ("allow_once", "allow_always")
_REJECT_KINDS = ("reject_once", "reject_always")


def select_option(options: List[Dict[str, Any]], allow: bool) -> Dict[str, Any]:
    """Build the ``RequestPermissionResponse`` for a decision.

    Prefers the ``*_once`` option; an agent offering no matching option gets
    ``cancelled`` rather than the opposite decision.
    """
    for kind in _ALLOW_KINDS if allow else _REJECT_KINDS:
        for option in options:
            if option.get("kind") == kind and option.get("optionId") is not None:
                return {"outcome": {"outcome": "selected",
                                    "optionId": option["optionId"]}}
    return {"outcome": {"outcome": "cancelled"}}


class PermissionBridge:
    """Blocking answerer for ``session/request_permission``."""

    def __init__(
        self,
        store: ApprovalStore,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        poll_interval: float = 0.5,
        policy: Optional[ACPPermissionPolicy] = None,
    ) -> None:
        self._store = store
        self._timeout = max(0.0, float(timeout))
        self._poll = max(0.01, float(poll_interval))
        self._policy = policy

    @property
    def store(self) -> ApprovalStore:
        return self._store

    def decide(
        self, params: Dict[str, Any], *, cancelled: Optional[threading.Event] = None
    ) -> Dict[str, Any]:
        tool_call = params.get("toolCall") or {}
        options = list(params.get("options") or [])
        kind = tool_call.get("kind") or "other"
        title = tool_call.get("title") or str(tool_call.get("toolCallId", ""))
        coarse_key = f"{ACTION_TYPE}:{kind}"
        fine_key = f"{coarse_key}:{title}"
        tier = TIER_HIGH
        if self._policy is not None:
            if self._policy.auto_allow(params):
                logger.info("ACP %r auto-approved: %s under the %s bar",
                            title, self._policy.classify(params),
                            self._policy.context)
                return select_option(options, True)
            tier = self._policy.tier(params)

        for key in (coarse_key, fine_key):
            rule = self._store.get_permission(key)
            if rule is not None and rule.decision == DECISION_ALWAYS_APPROVE:
                return select_option(options, True)
            if rule is not None and rule.decision == DECISION_ALWAYS_DENY:
                return select_option(options, False)

        action = self._store.queue_action(
            action_type=ACTION_TYPE,
            description=f"ACP agent asks permission: {title}",
            payload={
                "session_id": params.get("sessionId"),
                "tool_call_id": tool_call.get("toolCallId"),
                "kind": kind,
                "title": title,
                "class": self._policy.classify(params) if self._policy else None,
                "raw_input": tool_call.get("rawInput"),
                "options": [
                    {k: o.get(k) for k in ("optionId", "name", "kind")}
                    for o in options
                ],
            },
            permission_key=fine_key,
            tier=tier,
            ttl_hours=max(1, math.ceil(self._timeout / 3600)),
        )
        deadline = time.monotonic() + self._timeout
        while True:
            current = self._store.get_action(action.id)
            status = current.status if current is not None else STATUS_DENIED
            if status == STATUS_APPROVED:
                return select_option(options, True)
            if status in (STATUS_DENIED, STATUS_EXPIRED):
                return select_option(options, False)
            if cancelled is not None and cancelled.is_set():
                self._store.update_status(action.id, STATUS_DENIED)
                return {"outcome": {"outcome": "cancelled"}}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(self._poll, remaining))
        self._store.update_status(action.id, STATUS_EXPIRED)
        logger.warning(
            "ACP permission for %r not granted within %ss; rejected",
            title, self._timeout,
        )
        return select_option(options, False)


__all__ = ["ACTION_TYPE", "DEFAULT_TIMEOUT_SECONDS", "PermissionBridge",
           "select_option"]
