"""A conversation holding the owner's private material asks before it leaves.

A turn that read the owner's notes, messages, mail or contacts, or surfaced
what looks like PII or a secret, carries those labels on its executor. Every
model call of the turn names them to context in ``x-pronis-taint``.
context knows where a model runs (this box, another of the owner's, a
friend's, a cloud) and refuses to send such a conversation off the owner's
computers with ``private_context``. The engine then asks on a card, and on a
yes repeats the call with ``x-pronis-private-ok``. Only a fixed recipient and
the same private labels can reuse a yes within that run.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, Optional

from openjarvis.security.taint import PRIVATE_OUTPUT_TOOLS, TaintLabel, review_matches

TAINT_HEADER = "x-pronis-taint"
PRIVATE_OK_HEADER = "x-pronis-private-ok"
REFUSAL = "private_context"
PRIVATE_LABELS = frozenset(
    {TaintLabel.USER_PRIVATE, TaintLabel.PII, TaintLabel.SECRET}
)
# The tool the card names: it reads as what it is, remembered apart from tools.
CARD_TOOL = "send_to_model"
_CREDENTIAL = re.compile(
    r"(?:^|[./:_-])(?:sk|pk|api|gh[pousr]|github_pat|hf|token|key|password|"
    r"bearer|secret|xox[a-z]|xapp)[:_-]|"
    r"(?:^|[./:_-])(?:AKIA|ASIA)[A-Z0-9]{16}(?=$|[./:_-])",
    re.I,
)


# Show only IDs shaped like a model's: a dot starts a version or size (3.5, 0.8B,
# 2.5vl) or a quant (.Q4_K_M, .i1), so an ordinary hostname (nas.local) stays hidden.
# 64 characters cover the whole model part, tag included. Surface's avatar/state.js
# holds the same rules.
_MODEL_LABEL = (
    r"[a-zA-Z0-9]+(?:[-_][a-zA-Z0-9]+"
    r"|\.(?:[0-9]+[a-zA-Z]{0,3}|i[0-9]|I?Q[0-9]|[bB]?[fF][0-9]+))*"
)
_NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_MODEL_PART = r"(?=[a-zA-Z0-9._:/-]{1,64}$)" + _MODEL_LABEL
_TAG = rf"(?::{_MODEL_LABEL})?"
_MODEL_ID = re.compile(
    # A friend's: shared/<box>/<model>, where the model may itself be a path.
    r"shared/[a-z0-9][a-z0-9-]{0,31}/"
    rf"{_MODEL_PART}(?:/{_MODEL_LABEL}){{0,3}}(?:\.(?:gguf|GGUF))?{_TAG}"
    # A cloud's: <vendor>/<model>, which context sends to that exact model.
    # openrouter/ is left out: its rows (auto) pick the model themselves. Another
    # vendor's router cannot be told by its name: docs/trust.md in pronis says so.
    rf"|(?!(?:shared|box|openrouter)/)(?=[a-z0-9-]{{1,32}}/){_NAME}/"
    rf"{_MODEL_PART}{_TAG}"
)
_SHIFTING_MODELS = frozenset({"any-shared", "shared", "any", "shared/any", "auto"})
# Reviewed names for the card only, not a change to which tools mark taint.
_REVIEW_SOURCES = PRIVATE_OUTPUT_TOOLS | {"setup_log", "system_status"}
_Grant = tuple[str, str, str, tuple[str, ...]]
_Policy = tuple[bool, frozenset[str]] | None


def _owner() -> tuple[threading.Thread, asyncio.Task | None]:
    try:
        task = asyncio.current_task()
    except RuntimeError:  # no event loop in a sync worker
        task = None
    return threading.current_thread(), task


def _stopped() -> bool:
    from openjarvis.agents import turn_stop

    return turn_stop.stopped()


def _approval_gate(callback: Callable[[str], bool] | None):
    from openjarvis.security.approval_gate import ApprovalGate

    gate = getattr(callback, "__self__", None)
    return gate if isinstance(gate, ApprovalGate) and callback == gate.confirm else None


def _policy(callback: Callable[[str], bool] | None) -> _Policy:
    gate = _approval_gate(callback)
    return gate.model_consent_policy() if gate is not None else None


@dataclass
class _Turn:
    executor: Any
    cancellations: tuple[threading.Event, ...] = ()
    confirm_override: Callable[[str], bool] | None = None
    inherited_labels: tuple[str, ...] = ()
    owner: tuple[threading.Thread, asyncio.Task | None] = field(default_factory=_owner)
    approved: set[_Grant] = field(default_factory=set)
    approved_by: tuple[Callable[[str], bool] | None, _Policy] | None = None
    closed_labels: tuple[str, ...] | None = None

    def labels(self) -> tuple[str, ...]:
        if self.closed_labels is not None:
            return self.closed_labels
        held = getattr(getattr(self.executor, "taint", None), "labels", ()) or ()
        private = {label.value for label in held if label in PRIVATE_LABELS}
        return tuple(sorted(private.union(self.inherited_labels)))

    def active(self) -> bool:
        return (self.closed_labels is None
                and not any(cancelled.is_set() for cancelled in self.cancellations)
                and not _stopped())

    def owns_grants(self) -> bool:
        return self.active() and self.owner == _owner()

    def confirm_callback(self) -> Callable[[str], bool] | None:
        if self.confirm_override is not None:
            return self.confirm_override
        return getattr(self.executor, "_confirm_callback", None)

    def check_grants(self) -> None:
        callback = self.confirm_callback()
        if self.approved_by != (callback, _policy(callback)):
            self.approved.clear()

    def close(self) -> None:
        # A copied context must not lose the old run's taint when the shared
        # executor is reset to serve another conversation.
        self.closed_labels = self.labels()
        self.approved.clear()
        self.approved_by = None


_turn: ContextVar[Optional[_Turn]] = ContextVar("model_egress_turn", default=None)


def _new_turn(
    executor: Any, cancelled: threading.Event | None = None,
    confirm: Callable[[str], bool] | None = None,
) -> _Turn:
    # Nested work inherits private labels and stop signals, never consent.
    parent = _turn.get()
    cancellations = parent.cancellations if parent is not None else ()
    inherited = parent.labels() if parent is not None else ()
    if cancelled is not None:
        cancellations += (cancelled,)
    return _Turn(executor, cancellations, confirm, inherited_labels=inherited)


@contextmanager
def turn(
    executor: Any, *, fresh: bool = False, cancelled: threading.Event | None = None,
    confirm: Callable[[str], bool] | None = None,
) -> Iterator[None]:
    """Name the executor's labels, opening a new scope at a run boundary."""
    current = _turn.get()
    if not fresh and (executor is None or (
        current is not None and current.executor is executor
    )):
        yield
        return
    scope = _new_turn(executor, cancelled, confirm)
    token = _turn.set(scope)
    try:
        yield
    finally:
        scope.close()
        _turn.reset(token)


async def scoped_stream(
    executor: Any, source: AsyncGenerator[str, None],
) -> AsyncGenerator[str, None]:
    """Keep one run's consent inside the producer, never in the SSE consumer."""
    scope = _new_turn(executor)
    try:
        while True:
            token = _turn.set(scope)
            try:
                frame = await anext(source)
            except StopAsyncIteration:
                return
            finally:
                _turn.reset(token)
            yield frame
    finally:
        scope.close()
        await source.aclose()


def bind(executor: Any) -> None:
    """``turn`` for a request's own task, where the whole stream is the turn."""
    _turn.set(_new_turn(executor))


def _safe_destination(model: Any) -> str | None:
    if (
        isinstance(model, str)
        and _MODEL_ID.fullmatch(model)
        and _SHIFTING_MODELS.isdisjoint(
            model.lower().partition(":")[0].split("/")[1:]
        )
        and not _CREDENTIAL.search(model)
        # Turning off generic turn detection must not reveal a credential here.
        and not review_matches(model, force_generic=True)
    ):
        return model
    return None


def _grant(
    model: str, destination: str | None, recipient: str, labels: tuple[str, ...],
) -> _Grant | None:
    if (model and destination and model.lower() not in _SHIFTING_MODELS
            and destination.lower() not in _SHIFTING_MODELS):
        return recipient, model, destination, labels
    return None


def _is_image(part: object) -> bool:
    # Match Context's boxes.image_count: either type qualifies regardless of
    # the value or validity of the image URL itself.
    return isinstance(part, dict) and part.get("type") in ("image_url", "input_image")


def _has_images(payload: dict | None) -> bool:
    messages = payload.get("messages") if payload is not None else None
    return isinstance(messages, list) and any(
        _is_image(part)
        for message in messages
        if isinstance(message, dict) and isinstance(message.get("content"), list)
        for part in message["content"]
    )


def headers(
    model: str, payload: Optional[dict] = None, *, recipient: str = "",
) -> Dict[str, str]:
    """What a model call of this turn tells context; empty when nothing is."""
    current = _turn.get()
    if current is None or not (labels := current.labels()):
        return {}
    said = {TAINT_HEADER: ",".join(labels)}
    if current.approved and current.owns_grants():
        current.check_grants()
        if current.approved and not _has_images(payload):
            dest = _safe_destination(model if payload is None else payload.get("model"))
            if _grant(model, dest, recipient, labels) in current.approved:
                said[PRIVATE_OK_HEADER] = "1"
    return said


def _wire_calls(message: dict) -> list:
    calls = message.get("tool_calls")
    return calls if isinstance(calls, list) else []


def _wire_function(call: object) -> dict:
    function = call.get("function") if isinstance(call, dict) else None
    return function if isinstance(function, dict) else {}


def _message_review(position: int, message: dict, source: str | None) -> dict:
    """Describe the wire message, not executor history or a guessed source."""
    role = message.get("role")
    if role not in ("user", "system", "assistant", "tool"):
        role = "other"
    row = {"position": position, "role": role}
    if source is not None:
        row["source"] = source
    content = message.get("content")
    texts = []
    if isinstance(content, list):
        texts = [
            part["text"] for part in content if isinstance(part, dict)
            and part.get("type") == "text" and isinstance(part.get("text"), str)
        ]
        images = sum(_is_image(part) for part in content)
        if images:
            row["images"] = images
    elif isinstance(content, str):
        texts.append(content)
    calls = _wire_calls(message)
    if calls:
        row["calls"] = len(calls)
        for call in calls:
            arguments = _wire_function(call).get("arguments")
            if isinstance(arguments, str):
                texts.append(arguments)
    row["chars"] = sum(map(len, texts))
    # Never match across separate content parts or tool arguments. Bound both
    # the detector work and the size of the record stored for a long history.
    remaining = 8192
    matches: Counter[str] = Counter()
    for text in texts:
        matches.update(review_matches(text[:remaining]))
        remaining -= len(text)
        if remaining < 0:
            row["partial"] = True
            break
    if matches:
        row["matches"] = matches
    return row


def _review_source(name: Any) -> str | None:
    return name if isinstance(name, str) and name in _REVIEW_SOURCES else None


def _review_rows(messages: list[dict], start: int) -> list[dict]:
    # A result often has a call id but no name. Look back through its tool
    # results to the preceding assistant batch, even at the 40-row cutoff.
    first = start
    while first > 0 and messages[first].get("role") == "tool":
        first -= 1
    calls: dict[str, str | None] = {}
    rows = []
    for i in range(first, len(messages)):
        message = messages[i]
        source = None
        role = message.get("role")
        if role == "tool":
            name, call_id = message.get("name"), message.get("tool_call_id")
            if isinstance(call_id, str) and call_id in calls:
                candidate = calls[call_id]
                if name is None or name == candidate:
                    source = candidate
                calls[call_id] = None  # do not attribute repeated results
            else:
                source = _review_source(name)
        else:
            calls.clear()
            if role == "assistant":
                for call in _wire_calls(message):
                    call_id = call.get("id") if isinstance(call, dict) else None
                    if isinstance(call_id, str) and call_id:
                        name = _wire_function(call).get("name")
                        calls[call_id] = (
                            None if call_id in calls else _review_source(name)
                        )
        if i >= start:
            rows.append(_message_review(i + 1, message, source))
    return rows


@dataclass(frozen=True)
class Consent:
    scope: _Turn
    labels: tuple[str, ...]
    grant: _Grant | None
    callback: Callable[[str], bool]
    policy: _Policy
    prompt: str

    def confirm(self, abandoned: threading.Event | None = None) -> str:
        """May block in a worker; does not change run state."""
        from openjarvis.security.approval_gate import _auto_approve, _ConfirmationOff

        gate = _approval_gate(self.callback)
        if gate is not None:
            return gate.confirm_result(
                self.prompt,
                cancelled=lambda: (
                    not self.scope.active()
                    or (abandoned is not None and abandoned.is_set())
                    or self.scope.confirm_callback() is not self.callback
                    or gate.model_consent_policy() != self.policy
                ),
            )
        if self.callback is _auto_approve or isinstance(
            self.callback, _ConfirmationOff
        ):
            return "unavailable"
        # Existing callbacks (CLI, API embedders) still return a boolean.
        try:
            return "approved" if self.callback(self.prompt) else "denied"
        except Exception:
            return "unavailable"

    async def confirm_async(self) -> str:
        abandoned = threading.Event()
        try:
            return await asyncio.to_thread(self.confirm, abandoned)
        finally:
            # to_thread cancellation does not interrupt a blocking callback.
            abandoned.set()

    def retry_headers(self, decision: str) -> Dict[str, str]:
        """Use a yes for this payload, and remember it only in its owning run."""
        from openjarvis.engine._base import ModelConsentError

        if decision != "approved":
            raise ModelConsentError(decision)
        callback = self.scope.confirm_callback()
        if (self.scope is not _turn.get() or not self.scope.active()
                or self.labels != self.scope.labels() or self.callback is not callback
                or self.policy != _policy(callback)):
            raise ModelConsentError()
        if self.grant and self.scope.owns_grants():
            self.scope.check_grants()
            self.scope.approved_by = (self.callback, self.policy)
            self.scope.approved.add(self.grant)
        return {TAINT_HEADER: ",".join(self.labels), PRIVATE_OK_HEADER: "1"}


def request(
    model: str, payload: Optional[dict] = None, *, recipient: str = "",
) -> Consent | None:
    """Prepare the owner's card about the pending model call."""
    current = _turn.get()
    if current is None or not current.active():
        return None
    confirm = current.confirm_callback()
    labels = current.labels()
    if confirm is None or not labels:
        return None
    # The gate stores the arguments and publishes the prompt. Only a constrained
    # model ID, fixed vocabulary and counts may cross that boundary.
    # Context can substitute a vision model even for a fixed explicit ID.
    # Scan all wire messages, not just the bounded inventory shown on the card.
    has_images = _has_images(payload)
    destination = None if has_images else _safe_destination(
        model if payload is None else payload.get("model"),
    )
    grant = (
        _grant(model, destination, recipient, labels) if current.owns_grants() else None
    )
    warning_scope = (
        "to this model for the rest of this turn" if grant else "for this request only"
    )
    args: dict = {
        "warning": "Send private data outside your devices " + warning_scope,
        "model": destination,
        "scope": "turn" if grant else "request",
    }
    if payload:
        args["has_images"] = has_images
        messages = payload["messages"]
        start = max(0, len(messages) - 40)
        args["review"] = {
            "total": len(messages),
            "tools": len(payload.get("tools") or []),
            "messages": _review_rows(messages, start),
        }
    prompt = (
        f"Allow execution of tool '{CARD_TOOL}' with args {json.dumps(args)}?"
        f" [taint: {', '.join(labels)}]"
    )
    return Consent(current, labels, grant, confirm, _policy(confirm), prompt)


def approve(model: str, payload: Optional[dict] = None) -> bool:
    """Boolean compatibility helper for callers that only need the decision."""
    from openjarvis.engine._base import ModelConsentError

    pending = request(model, payload)
    if pending is None:
        return False
    try:
        pending.retry_headers(pending.confirm())
    except ModelConsentError:
        return False
    return True


def refused(status: int, body: str) -> bool:
    """True for context's refusal to send a private conversation away."""
    from openjarvis.engine._base import error_code

    return status == 403 and error_code(body) == REFUSAL


__all__ = [
    "CARD_TOOL",
    "PRIVATE_OK_HEADER",
    "REFUSAL",
    "TAINT_HEADER",
    "approve",
    "bind",
    "headers",
    "refused",
    "request",
    "scoped_stream",
    "turn",
]
