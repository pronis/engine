"""The cockpit talk a chat request belongs to, and what the owner granted it.

The cockpit names its talk in the ``x-hai-talk`` header; the chat route takes it only
from a principal that writes memory (the cockpit's own) and sets it here for the
request, so the agent's thread, its tools and the approval gate read it. A talk is
what keys the conversation's taint (``server/chat_taint.py``) and the owner's
per-talk grant: once they approve one ``vault_read`` in a talk, the gate lets the
rest of that talk's reads through. Grants live in this process only, so an engine
restart ends every one of them.
"""

from __future__ import annotations

import contextvars
import threading
from collections import OrderedDict

HEADER = "x-hai-talk"
#: The cockpit's saved mark that this talk read the owner's notes before, so a talk
#: whose taint this process no longer holds (a restart) still starts secret.
SECRET_HEADER = "x-hai-talk-secret"
#: Tools one approval covers for the rest of the talk. Anything else asks every time.
GRANTABLE: frozenset[str] = frozenset({"vault_read"})
_MAX_TALKS = 256
_ID_CHARS = 64

TALK: contextvars.ContextVar[str] = contextvars.ContextVar("hai_talk", default="")
SECRET: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "hai_talk_secret", default=False
)

_grants: "OrderedDict[str, set[str]]" = OrderedDict()
_lock = threading.Lock()


def begin(talk: str, secret: bool = False) -> None:
    """Name this request's talk; asyncio.to_thread and the tool runner carry it."""
    TALK.set(str(talk or "")[:_ID_CHARS])
    SECRET.set(bool(secret) and bool(talk))


def current() -> str:
    return TALK.get()


def grant(talk: str, tool: str) -> None:
    if not talk or tool not in GRANTABLE:
        return
    with _lock:
        _grants.setdefault(talk, set()).add(tool)
        _grants.move_to_end(talk)
        while len(_grants) > _MAX_TALKS:
            _grants.popitem(last=False)


def granted(talk: str, tool: str) -> bool:
    if not talk or tool not in GRANTABLE:
        return False
    with _lock:
        return tool in _grants.get(talk, ())
