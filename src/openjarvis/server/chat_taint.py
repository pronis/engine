"""Taint for one chat conversation on the agent's shared executor.

One agent and one ``ToolExecutor`` serve every ``/v1/chat/completions``
request, one run at a time. Under ``security.taint_tracking`` taint only
widens, so without this it would pile up across unrelated conversations. The
clients post plain user/assistant turns (no tool results, no conversation id),
so the history cannot carry the EXTERNAL label: it is remembered here, keyed
by the cockpit's talk id when the request names one (``security/talk_scope.py``),
else by the conversation's first user message. The labels are also kept in
``talk_taint.db`` (a key and label names, never a word of the talk), so neither an
engine restart nor a long list of newer talks cleans one. A talk the cockpit marked
secret that has no such record read something private we cannot name, so it starts
with every label in ``UNKNOWN``; so does any conversation while the file cannot be
read.

shortcut: without a talk id, two live conversations opening with the same text
share one record, so opening a new one clears the older one's labels, and a client
that trims the opening message starts clean. A client that sends a talk id has
neither limit.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
from collections import OrderedDict
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from openjarvis.core.paths import get_config_dir
from openjarvis.security import talk_scope
from openjarvis.security.file_utils import secure_create
from openjarvis.security.taint import TaintLabel, TaintSet

logger = logging.getLogger(__name__)

#: What a conversation counts as having read when nothing says what it read.
UNKNOWN = TaintSet.from_labels(TaintLabel.SECRET, TaintLabel.CHAT, TaintLabel.EXTERNAL)
#: How many stay in memory; the file keeps them all (about 100 bytes each).
_MAX_CONVERSATIONS = 256
_taints: "OrderedDict[str, TaintSet]" = OrderedDict()
#: Conversations whose last save failed: held in memory, and tried at every next save.
_unsaved: set[str] = set()
_guard = threading.Lock()


def _key(first_user_message: str) -> str:
    return hashlib.sha256((first_user_message or "").encode()).hexdigest()


def _path() -> Path:
    return get_config_dir() / "talk_taint.db"


def _open() -> sqlite3.Connection:
    db = sqlite3.connect(secure_create(_path()), timeout=1)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS taint (key TEXT PRIMARY KEY, labels TEXT)"
        )
    except BaseException:
        db.close()
        raise
    return db


def _recall(key: str) -> TaintSet | None:
    """A conversation's labels, or None when there is no record. Holds ``_guard``."""
    if key in _taints:
        return _taints[key]
    try:
        with closing(_open()) as db:
            row = db.execute("SELECT labels FROM taint WHERE key=?", (key,)).fetchone()
        return (
            TaintSet.from_labels(*(TaintLabel(v) for v in row[0].split(",") if v))
            if row
            else None
        )
    except (sqlite3.Error, OSError, ValueError):
        logger.exception("the talks' private marks could not be read; assuming all")
        return UNKNOWN


def _keep(key: str, taint: TaintSet) -> None:
    """Remember *taint* in memory and, when it changed, on disk. Holds ``_guard``."""
    if _taints.get(key) != taint:
        _unsaved.add(key)
    _taints[key] = taint
    _taints.move_to_end(key)
    if _unsaved:
        try:
            with closing(_open()) as db, db:
                for k in _unsaved & _taints.keys():
                    labels = ",".join(sorted(v.value for v in _taints[k].labels))
                    if labels:
                        db.execute("REPLACE INTO taint VALUES (?, ?)", (k, labels))
                    else:
                        db.execute("DELETE FROM taint WHERE key=?", (k,))
            _unsaved.clear()
        except (sqlite3.Error, OSError):
            logger.exception("the talks' private marks could not be saved; will retry")
    # Only a saved conversation may leave memory.
    extra = max(0, len(_taints) - _MAX_CONVERSATIONS)
    for old in [k for k in _taints if k not in _unsaved and k != key][:extra]:
        del _taints[old]


def mark_external(first_user_message: str, taint: TaintSet) -> None:
    """Fold *taint* into a conversation's record, for content that reached it
    outside the executor (Deep Research calling a tool directly), so the next
    chat turn starts with it."""
    key = _key(first_user_message)
    with _guard:
        _keep(key, (_recall(key) or TaintSet()).union(taint))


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
            seed = _recall(key)
    else:
        first_user = next((m for m in turns if getattr(m, "role", "") == "user"), None)
        key = _key(getattr(first_user, "content", "") or "")
        # A single turn opens a conversation: it starts clean.
        with _guard:
            seed = _recall(key) if len(turns) > 1 else None
    if talk_scope.SECRET.get() and not (seed and seed.has(TaintLabel.SECRET)):
        seed = (seed or TaintSet()).union(UNKNOWN)
    executor.reset_taint(seed)
    try:
        yield
    finally:
        with _guard:
            _keep(key, executor.taint)
