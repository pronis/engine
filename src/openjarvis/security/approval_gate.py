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
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from openjarvis.security import talk_scope
from openjarvis.security.approval_policy import (
    ALWAYS_ASK,
    AUTONOMOUS,
    always_asks,
    auto_approved,
    classify_tool_call,
    current_origin,
    is_policy_on,
    names_secret,
)
from openjarvis.security.model_egress import CARD_TOOL
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    TIER_HIGH,
    ApprovalReceipt,
    ApprovalStore,
    PendingAction,
)

logger = logging.getLogger(__name__)

ACTION_TYPE = "tool_call"
DEFAULT_TIMEOUT_SECONDS = 600.0

# ToolExecutor's prompt is the only thing a confirm_callback receives; the tool
# name is parsed back out of it to build the permission key.
_PROMPT_RE = re.compile(r"^Allow execution of tool '([^']+)' with args (.*)\?$", re.S)
# ``security.sink_policy_asks``: the same prompt with the violated labels on the
# end. The pattern above is anchored on a trailing "?" so it matches none of
# these, which is exactly the problem — without this one a taint ask falls to
# the "unknown" fallback below, and every such ask, for every tool, would then
# share the single permission key ``tool_call:unknown``. One "always approve"
# answer would cover all of them, and the queue row would not even name the
# tool. The two patterns are disjoint; this is tried first only for reading.
_TAINT_PROMPT_RE = re.compile(
    r"^Allow execution of tool '([^']+)' with args (.*)\? \[taint: ([^\]]+)\]$", re.S
)
# Appended to the permission key of a taint-policy ask, so "always approve this
# tool" — remembered from an ordinary confirmation — can never auto-approve a
# call carrying the owner's PII or a secret into the same tool.
TAINT_KEY_SUFFIX = "#taint"
# Appended for a private agent's call, so an answer about someone else's request is
# never remembered as one about the owner's own calls of that tool.
PRIVATE_KEY_SUFFIX = "#private"


def _auto_approve(prompt: str) -> bool:
    # Confirmation off means no human is asked, so an always-ask tool is denied.
    match = _TAINT_PROMPT_RE.match(prompt) or _PROMPT_RE.match(prompt)
    return not (match and (match.group(1) in ALWAYS_ASK or match.group(1) == CARD_TOOL))


def _is_model_consent_prompt(prompt: str) -> bool:
    return prompt.startswith(f"Allow execution of tool '{CARD_TOOL}' ")


class _ConfirmationOff:
    """Keep the caller's ordinary tool prompts, never allow a model send."""

    def __init__(self, tool_callback: Callable[[str], bool]) -> None:
        self._tool_callback = tool_callback

    def __call__(self, prompt: str) -> bool:
        return not _is_model_consent_prompt(prompt) and self._tool_callback(prompt)


def _default_store() -> ApprovalStore:
    from openjarvis.tools import proactive_tools

    return proactive_tools.get_store()


def is_enforced(security: Any) -> bool:
    """True only for a real ``enforce_tool_confirmation = True`` (never a mock)."""
    return getattr(security, "enforce_tool_confirmation", False) is True


def model_consent_approvers(security: Any) -> frozenset[str]:
    """The configured principal names that can answer a model consent card."""
    configured = getattr(security, "always_ask_approvers", None)
    if not isinstance(configured, list):
        return frozenset()
    return frozenset(
        name for name in configured if isinstance(name, str) and name.strip()
    )


class ApprovalGate:
    """Blocking confirm callback that waits on the approval queue."""

    def __init__(
        self,
        store: Optional[ApprovalStore] = None,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        bus: Any = None,
        poll_interval: float = 0.5,
        policy: Any = None,
        context: str = AUTONOMOUS,
        only: Optional[frozenset[str]] = None,
        taint_asks: bool = False,
        security: Any = None,
    ) -> None:
        self._store = store
        self._bus = bus
        self._timeout = max(0.0, float(timeout))
        self._poll = max(0.01, float(poll_interval))
        # ``security.approval_policy`` when on: classes, per-context bar,
        # channel origin and the outcome row. None keeps patch #2's gate.
        self._policy = policy
        self._security = security
        self._context = context
        # Tools this gate may ask about; any other is refused as if there were
        # no callback (the plain chat route asks for ALWAYS_ASK tools only).
        self.only = only
        # With ``only`` set, a prompt for a tool outside it is still put to the
        # human when it comes from the executor's taint paths (EXTERNAL gate,
        # per-call risky target, SINK_POLICY ask): the executor refuses an
        # uncovered ``requires_confirmation`` tool itself, via ``covers``, before
        # it ever calls the callback, so such a prompt here is a taint ask.
        self.taint_asks = taint_asks
        self._local = threading.local()

    def covers(self, tool: str) -> bool:
        return self.only is None or tool in self.only

    @property
    def store(self) -> ApprovalStore:
        if self._store is None:
            self._store = _default_store()
        if self._bus is not None and self._store.bus is None:
            self._store.bus = self._bus
        return self._store

    def confirm(self, prompt: str) -> bool:
        return self.confirm_result(prompt) == STATUS_APPROVED

    def model_consent_policy(self) -> tuple[bool, frozenset[str]]:
        return is_enforced(self._security), model_consent_approvers(self._security)

    def confirm_result(
        self, prompt: str, *, cancelled: Callable[[], bool] | None = None,
    ) -> str:
        """Return the decision for this invocation, not the last one on the gate."""
        try:
            return self._confirm(prompt, cancelled=cancelled)
        except Exception as exc:
            if not _is_model_consent_prompt(prompt):
                logger.exception("Approval gate failed; denying tool call")
                return "unavailable"
            failed_at = exc.__traceback__
        # Keep the failing locations, not the exception's text, notes or chain.
        # Raise outside the handler so logging receives only the safe exception.
        safe = RuntimeError("Private failure details redacted")
        try:
            raise safe.with_traceback(failed_at) from None
        except RuntimeError as redacted:
            redacted.__context__ = None  # the caller may itself be handling an error
            logger.warning("Model consent gate unavailable", exc_info=True)
        return "unavailable"

    def _confirm(
        self, prompt: str, *, cancelled: Callable[[], bool] | None = None,
    ) -> str:
        taint_match = _TAINT_PROMPT_RE.match(prompt)
        match = taint_match or _PROMPT_RE.match(prompt)
        tool = match.group(1) if match else "unknown"
        model_consent = tool == CARD_TOOL
        if model_consent:
            enabled, approvers = self.model_consent_policy()
            if not approvers:
                return "no_approver"
            if not enabled:
                return "unavailable"
        # An uncovered tool is a taint ask only when the gate was built to take
        # them and the prompt names a tool; an unparsed prompt stays refused.
        uncovered_taint_ask = not self.covers(tool) and self.taint_asks and match
        if not self.covers(tool) and not uncovered_taint_ask:
            return "unavailable"
        arguments = match.group(2) if match else prompt
        labels = taint_match.group(3) if taint_match else ""
        permission_key = f"{ACTION_TYPE}:{tool}"
        if labels or uncovered_taint_ask:
            permission_key += TAINT_KEY_SUFFIX
        store = self.store
        payload: dict[str, Any] = {"tool": tool, "arguments": arguments}
        if labels:
            # The owner is being asked *because of* these, so the queue has to
            # show them: without it the row is indistinguishable from a routine
            # confirmation of the same call.
            payload["taint"] = labels

        # A call naming a secret path asks whatever the bar; of what was
        # remembered, only a deny answers it.
        # The target a taint ask appends stops the arguments parsing, so they are
        # also read without it.
        secret = names_secret(arguments) or any(
            names_secret(arguments[: at.start()])
            for at in re.finditer(r" \[target: ", arguments)
        )
        # A private agent answers someone else: only the owner decides its calls,
        # each time (the bar and remembered rules skip a secret row, and only
        # ``always_ask_approvers`` may approve one); the card names who asks (D.131).
        asker = talk_scope.asker()
        if asker:
            secret = True
            if not model_consent:
                payload["agent"] = f"@jarvis for {asker}"
            payload["private"] = True
            permission_key += PRIVATE_KEY_SUFFIX
        if secret:
            payload["secret"] = True

        cls = None
        if self._policy is not None:
            cls = classify_tool_call(tool, arguments)
            payload["class"] = cls
            payload["context"] = self._context
            if not model_consent:
                payload.update(current_origin() or {})
        # One approved read covers the rest of the cockpit talk; a taint ask
        # never rides it.
        talk = talk_scope.current()
        grantable = bool(talk) and not (model_consent or labels or uncovered_taint_ask)
        if talk and not model_consent:
            payload["talk"] = talk
        if grantable and talk_scope.granted(talk, tool):
            logger.info("%s approved by this talk's earlier approval", tool)
            return STATUS_APPROVED
        # An install, or an ALWAYS_ASK tool, always asks: neither the bar nor a
        # remembered rule covers it.
        # Neither the bar nor a remembered rule answers a taint ask put to the
        # chat: it exists because outside content drove the call.
        # A secret call still takes a remembered "always deny": refusing never
        # loosens it.
        if not (model_consent or always_asks(tool, cls) or uncovered_taint_ask):
            rule = store.get_permission(permission_key)
            if rule is not None and rule.decision == DECISION_ALWAYS_DENY:
                return STATUS_DENIED
            if not secret:
                if rule is not None and rule.decision == DECISION_ALWAYS_APPROVE:
                    return STATUS_APPROVED
                # A taint-policy ask never rides the bar: it exists because the
                # call carries chat, PII or a secret, which the bar's class (a
                # web search is a "write") knows nothing of.
                if (
                    cls is not None
                    and not labels
                    and auto_approved(self._policy, self._context, cls)
                ):
                    return STATUS_APPROVED

        if cancelled is not None and cancelled():
            return "unavailable"
        receipt = ApprovalReceipt() if isinstance(store, ApprovalStore) else None
        queue_options: dict[str, Any] = {}
        if receipt is not None:
            queue_options["receipt"] = receipt
        if model_consent:
            queue_options["ttl_seconds"] = self._timeout
        try:
            action = store.queue_action(
                action_type=ACTION_TYPE,
                description=prompt,
                payload=payload,
                permission_key=permission_key,
                tier=TIER_HIGH,
                ttl_hours=max(1, math.ceil(self._timeout / 3600)),
                **queue_options,
            )
            decision = self._await_pending(
                store, action, tool, model_consent, cancelled,
            )
        except KeyboardInterrupt:
            if receipt is not None and receipt.action_id is not None:
                try:
                    store.resolve_pending(receipt.action_id, STATUS_EXPIRED)
                except Exception:
                    # Preserve the interrupt, never log exception details here.
                    logger.warning("Could not retire interrupted approval request")
            raise

        if decision == STATUS_APPROVED:
            if grantable:
                talk_scope.grant(talk, tool)
            if cls is not None and not model_consent:
                self._local.action_id = action.id
        return decision

    def _await_pending(
        self, store: ApprovalStore, action: PendingAction, tool: str,
        model_consent: bool, cancelled: Callable[[], bool] | None,
    ) -> str:
        wait = self._timeout
        if model_consent and isinstance(store, ApprovalStore):
            wall_remaining = (
                datetime.fromisoformat(action.expires_at) - datetime.now(timezone.utc)
            )
            wait = min(wait, wall_remaining.total_seconds())
        deadline = time.monotonic() + wait
        while True:
            if cancelled is not None and cancelled():
                if isinstance(store, ApprovalStore):
                    store.resolve_pending(action.id, STATUS_EXPIRED)
                else:
                    store.update_status(action.id, STATUS_EXPIRED)
                return "unavailable"
            current = store.get_action(action.id)
            if current is None:
                return "unavailable"
            status = current.status
            if status in (STATUS_APPROVED, STATUS_DENIED, STATUS_EXPIRED):
                return status
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # A disconnect or stop must wake the worker promptly even when
            # the gate is configured to read the store infrequently.
            wake = time.monotonic() + min(self._poll, remaining)
            while (delay := wake - time.monotonic()) > 0:
                if cancelled is not None and cancelled():
                    break
                time.sleep(min(0.05, delay) if cancelled is not None else delay)
        if model_consent and isinstance(store, ApprovalStore):
            # Do not overwrite an answer that won the race with this poll.
            if not store.resolve_pending(action.id, STATUS_EXPIRED):
                latest = store.get_action(action.id)
                return latest.status if latest is not None else "unavailable"
        else:
            store.update_status(action.id, STATUS_EXPIRED)
        logger.warning(
            "Approval for %s expired after %ss", tool, self._timeout
        )
        return STATUS_EXPIRED

    def record_outcome(self, tool: str, success: bool, summary: str = "") -> bool:
        """Land the write-once outcome row for the approval this thread got."""
        action_id = getattr(self._local, "action_id", None)
        if action_id is None:
            return False
        self._local.action_id = None
        try:
            return self.store.record_outcome(
                action_id, tool=tool, success=success, summary=summary
            )
        except Exception:
            logger.exception("Outcome row for %s not recorded", action_id)
            return False


def make_confirm_callback(
    security: Any,
    *,
    store: Optional[ApprovalStore] = None,
    bus: Any = None,
    when_off: Optional[Callable[[str], bool]] = _auto_approve,
    context: str = AUTONOMOUS,
    only: Optional[frozenset[str]] = None,
    taint_asks: bool = False,
) -> Optional[Callable[[str], bool]]:
    """Return the gate when the flag is on, else ``when_off`` (auto-approve).

    *context* is the caller's execution context (interactive / autonomous /
    headless); it only matters under ``security.approval_policy``.
    """
    if not is_enforced(security):
        return (
            _ConfirmationOff(when_off)
            if when_off is not None and when_off is not _auto_approve else when_off
        )
    timeout = getattr(security, "approval_timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    return ApprovalGate(
        store=store,
        timeout=timeout or DEFAULT_TIMEOUT_SECONDS,
        bus=bus,
        policy=security.approval_policy if is_policy_on(security) else None,
        context=context,
        only=only,
        taint_asks=taint_asks,
        security=security,
    ).confirm


def store_for(executor: Any) -> ApprovalStore:
    """The store a lane's gate parks in — the process store when it has none."""
    gate = getattr(getattr(executor, "_confirm_callback", None), "__self__", None)
    return gate.store if isinstance(gate, ApprovalGate) else _default_store()


__all__ = [
    "ACTION_TYPE",
    "ApprovalGate",
    "is_enforced",
    "make_confirm_callback",
    "store_for",
]
