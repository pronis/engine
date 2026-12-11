"""Stopping a chat turn from outside it.

The caller names its turn in the ``x-pronis-turn`` header. The agent runs in a worker
thread, so a hang-up does not reach it: it reads `stopped` between steps instead, and
a tool that leaves work running registers how to cut it with `on_stop`.
"""

from __future__ import annotations

import contextvars
import logging
import threading
from collections import OrderedDict
from typing import Callable

logger = logging.getLogger(__name__)

HEADER = "x-pronis-turn"
#: A finished turn is only forgotten once newer ones push it out: its end is not seen
#: on a request the caller hung up on.
KEPT_TURNS = 16


class Turn:
    def __init__(self) -> None:
        self.stopped = False
        self.cuts: list[Callable[[], None]] = []


_turns: OrderedDict[str, Turn] = OrderedDict()
_lock = threading.Lock()
TURN: contextvars.ContextVar[Turn | None] = contextvars.ContextVar(
    "chat_turn", default=None
)


def begin(turn_id: str) -> None:
    """Name this request's turn; asyncio.to_thread and the tool runner carry it."""
    turn = Turn()
    with _lock:
        _turns[turn_id] = turn
        while len(_turns) > KEPT_TURNS:
            _turns.popitem(last=False)
    TURN.set(turn)


def stopped() -> bool:
    turn = TURN.get()
    return turn is not None and turn.stopped


def _cut(cut: Callable[[], None]) -> None:
    try:
        cut()
    except Exception:  # noqa: BLE001 - one cut failing must not spare the others
        logger.exception("cutting a stopped turn's work failed")


def on_stop(cut: Callable[[], None]) -> None:
    """Call `cut` when this turn is stopped, at once if it already is."""
    turn = TURN.get()
    if turn is None:
        return
    with _lock:
        late = turn.stopped
        if not late:
            turn.cuts.append(cut)
    if late:
        _cut(cut)


def stop(turn_id: str) -> bool:
    """Stop a turn and cut what it started. False when no such turn is known."""
    with _lock:
        turn = _turns.get(turn_id)
        if turn is None:
            return False
        turn.stopped = True
        cuts, turn.cuts = turn.cuts, []
    for cut in cuts:
        _cut(cut)
    return True
