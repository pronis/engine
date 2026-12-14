"""The cockpit talk a chat request belongs to, and what the owner granted it.

The cockpit names its talk in the ``x-pronis-talk`` header; the chat route takes it only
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

HEADER = "x-pronis-talk"
#: The cockpit's saved mark that this talk read the owner's notes before, so a talk
#: whose taint this process no longer holds (a restart) still starts secret.
SECRET_HEADER = "x-pronis-talk-secret"
#: The same two limits as an older cockpit process spells them. They only ever narrow a
#: turn, so missing one would lift a limit; the names that grant something have no twin.
OLD_SECRET_HEADER = "x-hai-talk-secret"
OLD_TOOLS_OFF_HEADER = "x-hai-tools-off"
#: Tools one approval covers for the rest of the talk. Anything else asks every time.
GRANTABLE: frozenset[str] = frozenset({"vault_read"})
_MAX_TALKS = 256
_ID_CHARS = 64

TALK: contextvars.ContextVar[str] = contextvars.ContextVar("pronis_talk", default="")
SECRET: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "pronis_talk_secret", default=False
)

#: Tools the owner switched off for this turn in Talk's tools menu, comma-separated.
#: Any caller may send it: it only ever narrows what the agent is offered.
TOOLS_OFF_HEADER = "x-pronis-tools-off"
_MAX_OFF = 256
TOOLS_OFF: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
    "pronis_tools_off", default=frozenset()
)

#: Who a private managed agent answers (someone other than the owner, such as a
#: trusted ``@jarvis`` caller), or "" for the owner. While set, a tool whose output is
#: secret asks the owner first, and every call the gate is asked about is answered by
#: the owner alone, never by the bar or a remembered rule.
ASKER: contextvars.ContextVar[str] = contextvars.ContextVar("pronis_asker", default="")
#: The vaults a managed agent is pinned to (its config's ``vaults``), or () for none.
#: The vault tools refuse any other; it grants nothing by itself (see ``skips_card``
#: in research), since any engine token holder can create an agent.
VAULTS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "pronis_vaults", default=()
)
#: The chat room a managed agent's turn was started from (its config's ``room``), or "".
#: ``chat_messages`` reads this room and no other: the model never names one.
ROOM: contextvars.ContextVar[str] = contextvars.ContextVar("pronis_room", default="")
#: Tools whose current output a guest's `@claude` run is shown (its config's
#: ``context_tools``), or () for none; the code tool runs only those that opt in
#: with ``guest_context``.
CONTEXT_TOOLS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "pronis_context_tools", default=()
)
#: The asker's label when a private agent's config names none.
SOMEONE_ELSE = "someone else"
_ASKER_CHARS = 80

_grants: "OrderedDict[str, set[str]]" = OrderedDict()
_lock = threading.Lock()


def begin(talk: str, secret: bool = False) -> None:
    """Name this request's talk; asyncio.to_thread and the tool runner carry it."""
    TALK.set(str(talk or "")[:_ID_CHARS])
    SECRET.set(bool(secret))


def current() -> str:
    return TALK.get()


def begin_tools_off(header: str) -> None:
    """Set on every request, so a worker thread never keeps a past turn's switches."""
    names = (n.strip() for n in str(header or "").split(",")[:_MAX_OFF])
    TOOLS_OFF.set(frozenset(n for n in names if n and len(n) <= _ID_CHARS))


def tools_off() -> frozenset[str]:
    return TOOLS_OFF.get()


def begin_agent(config: object) -> None:
    """Name who this managed-agent run answers, from its record's ``config``.

    Set on every run, owner's included: a worker thread keeps its context between
    runs, so a value left by a friend's run must not reach the next one.
    """
    cfg = config if isinstance(config, dict) else {}
    label = ""
    if cfg.get("private") is True:
        asker = cfg.get("asker")
        label = (asker.strip() if isinstance(asker, str) else "")[:_ASKER_CHARS]
        label = label or SOMEONE_ELSE
    ASKER.set(label)
    pinned = cfg.get("vaults")
    if not isinstance(pinned, list):
        pinned = []
    VAULTS.set(tuple(str(v)[:_ID_CHARS] for v in pinned if isinstance(v, str) and v))
    ctx = cfg.get("context_tools")
    if not isinstance(ctx, list):
        ctx = []
    CONTEXT_TOOLS.set(
        tuple(str(t)[:_ID_CHARS] for t in ctx[:_MAX_OFF] if isinstance(t, str) and t)
    )
    room = cfg.get("room")
    room = room.strip() if isinstance(room, str) else ""
    # Never cut short: a truncated id would name another room, or none.
    ROOM.set(room if len(room) <= _ID_CHARS else "")


def vaults() -> tuple[str, ...]:
    """The vaults this managed agent may read, first one the default; () for no pin."""
    return VAULTS.get()


def context_tools() -> tuple[str, ...]:
    """The tools whose output this guest run is shown; () for none."""
    return CONTEXT_TOOLS.get()


def room() -> str:
    """The chat this managed-agent run was started from, or "" when none."""
    return ROOM.get()


def asker() -> str:
    """Who a private agent answers, or "" when the owner is."""
    return ASKER.get()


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
