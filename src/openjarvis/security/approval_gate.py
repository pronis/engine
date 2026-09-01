"""Approval gate — a ``confirm_callback`` backed by the ``ApprovalStore``.

Enabled by ``security.enforce_tool_confirmation``. Instead of auto-approving,
the callback parks the tool call as a ``PendingAction`` and blocks its thread
until someone resolves it through ``/v1/approvals`` (or a remembered
permission rule answers first). No decision before the timeout is a denial,
so an unattended agent can never run a gated tool by default.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Any, Callable, Optional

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

ACTION_TYPE = "tool_call"
DEFAULT_TIMEOUT_SECONDS = 600.0

# ToolExecutor's prompt is the only thing a confirm_callback receives; the tool
# name is parsed back out of it to build the permission key.
_PROMPT_RE = re.compile(r"^Allow execution of tool '([^']+)' with args (.*)\?$", re.S)


def _auto_approve(_prompt: str) -> bool:
    return True


def _default_store() -> ApprovalStore:
    from openjarvis.tools import proactive_tools

    return proactive_tools.get_store()


def is_enforced(security: Any) -> bool:
    """True only for a real ``enforce_tool_confirmation = True`` (never a mock)."""
    return getattr(security, "enforce_tool_confirmation", False) is True


class ApprovalGate:
    """Blocking confirm callback that waits on the approval queue."""

    def __init__(
        self,
        store: Optional[ApprovalStore] = None,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        bus: Any = None,
        poll_interval: float = 0.5,
    ) -> None:
        self._store = store
        self._bus = bus
        self._timeout = max(0.0, float(timeout))
        self._poll = max(0.01, float(poll_interval))

    @property
    def store(self) -> ApprovalStore:
        if self._store is None:
            self._store = _default_store()
        if self._bus is not None and self._store.bus is None:
            self._store.bus = self._bus
        return self._store

    def confirm(self, prompt: str) -> bool:
        try:
            return self._confirm(prompt)
        except Exception:
            logger.exception("Approval gate failed; denying tool call")
            return False

    def _confirm(self, prompt: str) -> bool:
        match = _PROMPT_RE.match(prompt)
        tool = match.group(1) if match else "unknown"
        arguments = match.group(2) if match else prompt
        permission_key = f"{ACTION_TYPE}:{tool}"
        store = self.store

        rule = store.get_permission(permission_key)
        if rule is not None and rule.decision == DECISION_ALWAYS_APPROVE:
            return True
        if rule is not None and rule.decision == DECISION_ALWAYS_DENY:
            return False

        action = store.queue_action(
            action_type=ACTION_TYPE,
            description=prompt,
            payload={"tool": tool, "arguments": arguments},
            permission_key=permission_key,
            tier=TIER_HIGH,
            ttl_hours=max(1, math.ceil(self._timeout / 3600)),
        )
        deadline = time.monotonic() + self._timeout
        while True:
            current = store.get_action(action.id)
            status = current.status if current is not None else STATUS_DENIED
            if status == STATUS_APPROVED:
                return True
            if status in (STATUS_DENIED, STATUS_EXPIRED):
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(self._poll, remaining))
        store.update_status(action.id, STATUS_EXPIRED)
        logger.warning(
            "Tool call %s not approved within %ss; denied", tool, self._timeout
        )
        return False


def make_confirm_callback(
    security: Any,
    *,
    store: Optional[ApprovalStore] = None,
    bus: Any = None,
    when_off: Optional[Callable[[str], bool]] = _auto_approve,
) -> Optional[Callable[[str], bool]]:
    """Return the gate when the flag is on, else ``when_off`` (auto-approve)."""
    if not is_enforced(security):
        return when_off
    timeout = getattr(security, "approval_timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    return ApprovalGate(
        store=store, timeout=timeout or DEFAULT_TIMEOUT_SECONDS, bus=bus
    ).confirm


__all__ = ["ACTION_TYPE", "ApprovalGate", "is_enforced", "make_confirm_callback"]
