"""Taint for one chat conversation on the agent's shared executor.

One agent and one ``ToolExecutor`` serve every ``/v1/chat/completions``
request, one run at a time. Under ``security.taint_tracking`` taint only
widens, so without this it would pile up across unrelated conversations. The
clients post plain user/assistant turns (no tool results, no conversation id),
so the history cannot carry the EXTERNAL label: it is remembered here, keyed
by the cockpit's talk id when the request names one (``security/talk_scope.py``),
else by the conversation's first user message. A talk the cockpit marked secret
(it read the owner's notes earlier) starts with the SECRET label whatever this
process remembers, so an engine restart does not clean it.

shortcut: without a talk id, two live conversations opening with the same text
share taint (over-cautious, never leaky), and a client that trims the opening
message starts clean.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

from openjarvis.security import talk_scope
from openjarvis.security.taint import TaintLabel, TaintSet

_MAX_CONVERSATIONS = 256
_taints: "OrderedDict[str, TaintSet]" = OrderedDict()
_guard = threading.Lock()


def _key(first_user_message: str) -> str:
    return hashlib.sha256((first_user_message or "").encode()).hexdigest()


def mark_external(first_user_message: str, taint: TaintSet) -> None:
    """Fold *taint* into a conversation's record, for content that reached it
    outside the executor (Deep Research calling a tool directly), so the next
    chat turn starts with it."""
    key = _key(first_user_message)
    with _guard:
        _taints[key] = _taints.get(key, TaintSet()).union(taint)
        _taints.move_to_end(key)
        while len(_taints) > _MAX_CONVERSATIONS:
            _taints.popitem(last=False)


@contextmanager
def conversation_taint(agent: Any, messages: Sequence[Any]) -> Iterator[None]:
    """Run one chat request with this conversation's taint, and keep it after.

    The caller holds the agent's lock, so no other request touches the
    executor meanwhile. No-op when the agent has no tracking executor.
    """
    executor = getattr(agent, "_executor", None)
    if executor is None or getattr(executor, "taint_tracking", False) is not True:
        yield
        return
    turns = [
        m
        for m in messages
        if getattr(m, "role", "") != "system"
        and getattr(m, "_memory_context", False) is not True
    ]
    talk = talk_scope.current()
    if talk:
        key = "talk:" + talk
        with _guard:
            seed = _taints.get(key)
        if talk_scope.SECRET.get():
            seed = (seed or TaintSet()).union(TaintSet.from_labels(TaintLabel.SECRET))
    else:
        first_user = next((m for m in turns if getattr(m, "role", "") == "user"), None)
        key = _key(getattr(first_user, "content", "") or "")
        # A single turn opens a conversation: it starts clean.
        with _guard:
            seed = _taints.get(key) if len(turns) > 1 else None
    executor.reset_taint(seed)
    try:
        yield
    finally:
        with _guard:
            _taints[key] = executor.taint
            _taints.move_to_end(key)
            while len(_taints) > _MAX_CONVERSATIONS:
                _taints.popitem(last=False)
