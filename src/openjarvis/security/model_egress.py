"""A conversation holding the owner's private material asks before it leaves.

A turn that read the owner's notes, messages, mail or contacts, or surfaced
what looks like PII or a secret, carries those labels on its executor. Every
model call of the turn names them to context in ``x-pronis-taint``.
context knows where a model runs (this box, another of the owner's, a
friend's, a cloud) and refuses to send such a conversation off the owner's
computers with ``private_context``. The engine then asks on a card, and on a
yes repeats the call with ``x-pronis-private-ok``; one yes covers that model
for the rest of the turn.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Set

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
    r"bearer|secret)[:_-]",
    re.I,
)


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
    """What a model call of this turn tells context; empty when nothing is."""
    current = _turn.get()
    labels = current.labels() if current is not None else []
    if not labels:
        return {}
    said = {TAINT_HEADER: ",".join(labels)}
    if model in current.approved:
        said[PRIVATE_OK_HEADER] = "1"
    return said


def _message_review(position: int, message: dict) -> dict:
    """Describe the wire message, not executor history or a guessed source."""
    role = message.get("role")
    if role not in ("user", "system", "assistant", "tool"):
        role = "other"
    row = {"position": position, "role": role}
    name = message.get("name")
    if role == "tool" and isinstance(name, str) and name in PRIVATE_OUTPUT_TOOLS:
        row["source"] = name
    content = message.get("content")
    texts = []
    if isinstance(content, list):
        texts = [part["text"] for part in content if part.get("type") == "text"]
        images = sum(part.get("type") == "image_url" for part in content)
        if images:
            row["images"] = images
    elif content:
        texts.append(content)
    calls = message.get("tool_calls") or []
    if calls:
        row["calls"] = len(calls)
        texts.extend(call["function"]["arguments"] for call in calls)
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


def approve(model: str, payload: Optional[dict] = None) -> bool:
    """Ask the owner, through the turn's own gate, to send this to *model*."""
    current = _turn.get()
    confirm = getattr(current.executor, "_confirm_callback", None) if current else None
    labels = current.labels() if current is not None else []
    if confirm is None or not labels:
        return False
    # The gate stores the arguments and publishes the prompt. Only a constrained
    # model ID, fixed vocabulary and counts may cross that boundary.
    destination = payload["model"] if payload else model
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,159}", destination)
        or ".." in destination or "//" in destination
        or _CREDENTIAL.search(destination)
        # Turning off generic turn detection must not reveal a credential here.
        or review_matches(destination, force_generic=True)
    ):
        destination = None
    args: dict = {
        "warning": (
            "Send private data outside your devices to this model"
            " for the rest of this turn"
        ),
        "model": destination,
    }
    if payload:
        messages = payload["messages"]
        start = max(0, len(messages) - 40)
        args["review"] = {
            "total": len(messages),
            "tools": len(payload.get("tools") or []),
            "messages": [
                _message_review(i, m) for i, m in enumerate(messages[start:], start + 1)
            ],
        }
    prompt = (
        f"Allow execution of tool '{CARD_TOOL}' with args {json.dumps(args)}?"
        f" [taint: {', '.join(labels)}]"
    )
    if not confirm(prompt):
        return False
    current.approved.add(model)
    return True


def refused(status: int, body: str) -> bool:
    """True for context's refusal to send a private conversation away."""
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
