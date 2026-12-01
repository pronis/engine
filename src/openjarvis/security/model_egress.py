"""A conversation holding the owner's private material asks before it leaves.

Security review G4 (2026-12-01). A turn that read his notes, messages, mail or
contacts, or surfaced what looks like PII or a secret, carries those labels on
its executor. Every model call of the turn names them to hai-context in
``x-pronis-taint``. hai-context is the one that knows where a model runs (this
box, another of his, a friend's, a cloud), and it refuses to send such a
conversation off his computers with ``private_context``. The engine then asks
him with a card, and on his yes repeats the call with ``x-pronis-private-ok``; one
yes covers that model for the rest of the turn.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Set

from openjarvis.security.taint import TaintLabel

TAINT_HEADER = "x-pronis-taint"
PRIVATE_OK_HEADER = "x-pronis-private-ok"
REFUSAL = "private_context"
PRIVATE_LABELS = frozenset(
    {TaintLabel.USER_PRIVATE, TaintLabel.PII, TaintLabel.SECRET}
)
# The tool the card names: it reads as what it is, remembered apart from tools.
CARD_TOOL = "send_to_model"


@dataclass
class _Turn:
    executor: Any
    approved: Set[str] = field(default_factory=set)

    def labels(self) -> List[str]:
        held = getattr(getattr(self.executor, "taint", None), "labels", ()) or ()
        return sorted(label.value for label in held if label in PRIVATE_LABELS)


_turn: ContextVar[Optional[_Turn]] = ContextVar("model_egress_turn", default=None)


@contextmanager
def turn(executor: Any) -> Iterator[None]:
    """Model calls inside name *executor*'s private labels; None changes nothing."""
    current = _turn.get()
    if executor is None or (current is not None and current.executor is executor):
        yield
        return
    token = _turn.set(_Turn(executor))
    try:
        yield
    finally:
        _turn.reset(token)


def bind(executor: Any) -> None:
    """``turn`` for a request's own task, where the whole stream is the turn."""
    _turn.set(_Turn(executor))


def headers(model: str) -> Dict[str, str]:
    """What a model call of this turn tells hai-context; empty when nothing is."""
    current = _turn.get()
    labels = current.labels() if current is not None else []
    if not labels:
        return {}
    said = {TAINT_HEADER: ",".join(labels)}
    if model in current.approved:
        said[PRIVATE_OK_HEADER] = "1"
    return said


def approve(model: str) -> bool:
    """Ask the owner, through the turn's own gate, to send this to *model*."""
    current = _turn.get()
    confirm = getattr(current.executor, "_confirm_callback", None) if current else None
    labels = current.labels() if current is not None else []
    if confirm is None or not labels:
        return False
    prompt = (
        f"Allow execution of tool '{CARD_TOOL}' with args {{'model': {model!r}}}?"
        f" [taint: {', '.join(labels)}]"
    )
    if not confirm(prompt):
        return False
    current.approved.add(model)
    return True


def refused(status: int, body: str) -> bool:
    """True for hai-context's refusal to send a private conversation away."""
    return status == 403 and f'"{REFUSAL}"' in body


__all__ = [
    "CARD_TOOL",
    "PRIVATE_OK_HEADER",
    "REFUSAL",
    "TAINT_HEADER",
    "approve",
    "bind",
    "headers",
    "refused",
    "turn",
]
