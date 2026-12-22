"""Agent loop guard — detect and prevent degenerate tool-calling loops."""

from __future__ import annotations

import hashlib
import re
import sys
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from openjarvis.core.events import EventBus, EventType


@dataclass(slots=True)
class LoopGuardConfig:
    """Configuration for the loop guard."""

    enabled: bool = True
    max_identical_calls: int = 3  # SHA-256 of (tool_name, arguments)
    ping_pong_window: int = 6  # detect A-B-A-B cycling
    # Calls one tool may make in one turn; 0 = no cap. Off by default: no tool is
    # marked as polling, and the cap refused `code` at its sixth distinct call.
    poll_tool_budget: int = 0
    max_context_messages: int = 100  # context overflow threshold
    warn_before_block: bool = True  # warn on first cycle, block on second
    # Calls one search tool may make in one turn; 0 = no cap. No warning first.
    search_budget: int = 3
    # Refused calls after which the turn gets no more tools; 0 = never.
    blocks_before_stop: int = 2


#: Asked, with no tools offered, once the model kept calling after the guard refused.
LOOP_STOPPED_ASK = (
    "Your last tool calls repeated without progress, so no tool will run any more"
    " in this turn. Answer the request now from what the tools returned above, and"
    " say plainly what you could not finish."
)
#: Added by code under that answer, so the person knows it may be incomplete.
LOOP_STOPPED_NOTE = (
    "_(I stopped a step that kept repeating, so this answer may be incomplete.)_"
)


# A search tool's name has `search` or `find` as a word, or is `docs`; `tool_search`
# loads tools rather than searching content, and `research` is a whole job.
_SEARCH_NAME = re.compile(r"(^|_)(search|find)(_|$)")


def is_search_tool(name: str) -> bool:
    """Whether *name* counts against ``search_budget``."""
    return name != "tool_search" and (name == "docs" or bool(_SEARCH_NAME.search(name)))


@dataclass(slots=True)
class LoopVerdict:
    """Result of a loop guard check."""

    blocked: bool = False
    reason: str = ""
    warned: bool = False
    _warn_key: str = field(default="", repr=False, compare=False)


class LoopGuard:
    """Detect and prevent degenerate agent loops.

    Features:
    1. Hash tracking: SHA-256 of (tool_name, args) blocks after max_identical_calls
    2. Ping-pong detection: Sliding window detects A-B-A-B or A-B-C-A-B-C patterns
    3. Poll-tool awareness: Tools with spec.metadata["polling"] = True
       get relaxed budget
    4. Context overflow recovery: 4-stage compression of message history
    """

    def __init__(self, config: LoopGuardConfig, *, bus: Optional[EventBus] = None):
        self._config = config
        self._bus = bus
        # Track call hashes and their counts
        self._call_counts: dict[str, int] = {}
        # Track tool name sequence for pattern detection
        self._tool_sequence: deque[str] = deque(maxlen=config.ping_pong_window * 2)
        # Track per-tool call counts (for polling budget)
        self._per_tool_counts: dict[str, int] = {}
        # Track cycle keys that have already been warned (for warn-before-block)
        self._warned_cycles: set[str] = set()
        self._search_counts: dict[str, int] = {}
        self._blocks = 0

        try:
            from openjarvis._rust_bridge import get_rust_module

            _rust = get_rust_module()
            self._rust_impl = _rust.LoopGuard(
                max_identical=config.max_identical_calls,
                max_ping_pong=(
                    config.ping_pong_window // 2 if config.ping_pong_window > 1 else 2
                ),
                poll_budget=config.poll_tool_budget or sys.maxsize,
            )
        except Exception:
            self._rust_impl = None

    @property
    def stuck(self) -> bool:
        """Whether this turn's calls were refused often enough to stop offering tools:
        a model that calls again after a refusal is ignoring it (2026-12-21)."""
        limit = self._config.blocks_before_stop
        return limit > 0 and self._blocks >= limit

    def check_call(self, tool_name: str, arguments: str) -> LoopVerdict:
        """Check whether a tool call should proceed or be blocked."""
        verdict = self._check_call(tool_name, arguments)
        if verdict.blocked:
            self._blocks += 1
        return verdict

    def _check_call(self, tool_name: str, arguments: str) -> LoopVerdict:
        budget = self._config.search_budget
        if budget > 0 and is_search_tool(tool_name):
            count = self._search_counts.get(tool_name, 0) + 1
            self._search_counts[tool_name] = count
            if count > budget:
                # A local model rewords a search for something absent 5 to 7 times
                # (tool_live_eval, 2026-11-24); the answer it owes is "not found".
                self._emit_triggered("search_budget", tool_name)
                return LoopVerdict(
                    blocked=True,
                    reason=(
                        f"this {tool_name} call did not run. {tool_name} already"
                        f" ran {budget} times in this turn, the most allowed, and"
                        f" no further {tool_name} search will run in this turn,"
                        " whatever its wording."
                        " Answer now from what the earlier searches returned, and say"
                        " plainly what was not found."
                    ),
                )
        if self._rust_impl is not None:
            rust_result = self._rust_impl.check(tool_name, arguments)
            # Support both raw Rust return (str | None) and LoopVerdict
            if isinstance(rust_result, LoopVerdict):
                verdict = rust_result
            elif rust_result is not None:
                self._emit_triggered("rust_guard", tool_name)
                verdict = LoopVerdict(blocked=True, reason=rust_result)
                verdict._warn_key = f"tool:{tool_name}"
            else:
                verdict = LoopVerdict()
        else:
            verdict = self._python_check(tool_name, arguments)

        # Wrap with warn-before-block logic
        if verdict.blocked and self._config.warn_before_block:
            cycle_key = verdict._warn_key or verdict.reason
            if cycle_key not in self._warned_cycles:
                self._warned_cycles.add(cycle_key)
                return LoopVerdict(blocked=False, warned=True, reason=verdict.reason)
        return verdict

    def _python_check(self, tool_name: str, arguments: str) -> LoopVerdict:
        """Pure-Python fallback when Rust backend is not available."""
        # 1. Hash tracking — identical calls
        call_hash = hashlib.sha256(f"{tool_name}:{arguments}".encode()).hexdigest()[:16]
        self._call_counts[call_hash] = self._call_counts.get(call_hash, 0) + 1
        if self._call_counts[call_hash] > self._config.max_identical_calls:
            self._emit_triggered("identical_call", tool_name)
            verdict = LoopVerdict(
                blocked=True,
                reason=(
                    f"Identical call to '{tool_name}' repeated "
                    f"{self._call_counts[call_hash]} times "
                    f"(max {self._config.max_identical_calls})."
                ),
            )
            verdict._warn_key = f"identical:{call_hash}"
            return verdict

        # 2. Per-tool budget (polling tools)
        self._per_tool_counts[tool_name] = self._per_tool_counts.get(tool_name, 0) + 1
        budget = self._config.poll_tool_budget
        if budget > 0 and self._per_tool_counts[tool_name] > budget:
            self._emit_triggered("poll_budget", tool_name)
            verdict = LoopVerdict(
                blocked=True,
                reason=(
                    f"Tool '{tool_name}' exceeded poll budget "
                    f"({self._config.poll_tool_budget})."
                ),
            )
            verdict._warn_key = f"poll:{tool_name}"
            return verdict

        # 3. Ping-pong detection
        self._tool_sequence.append(tool_name)
        if len(self._tool_sequence) >= self._config.ping_pong_window:
            if self._detect_ping_pong():
                self._emit_triggered("ping_pong", tool_name)
                verdict = LoopVerdict(
                    blocked=True,
                    reason="Repetitive tool-calling pattern detected (ping-pong).",
                )
                verdict._warn_key = "ping_pong"
                return verdict

        return LoopVerdict()

    def check_response(self, content: str) -> LoopVerdict:
        """Check whether an agent response indicates a loop. Reserved for future use."""
        return LoopVerdict()

    @staticmethod
    def _is_system(msg: object) -> bool:
        """Check if a message has role == system."""
        return getattr(msg, "role", None) == "system"

    @staticmethod
    def _is_tool(msg: object) -> bool:
        """Check if a message has role == tool."""
        return getattr(msg, "role", None) == "tool"

    def compress_context(self, messages: list) -> list:
        """Apply 4-stage context overflow recovery to message list.

        Stages:
        1. Summarize old tool results (replace content with "[Tool result truncated]")
        2. Sliding window — keep only recent messages
        3. Drop tool call/result pairs from the middle
        4. Truncate to system + last 2 exchanges
        """
        if len(messages) <= self._config.max_context_messages:
            return messages

        # Stage 1: Truncate old tool result messages
        threshold = len(messages) // 2
        compressed = []
        for i, msg in enumerate(messages):
            if i < threshold and self._is_tool(msg):
                from openjarvis.core.types import Message, Role

                compressed.append(
                    Message(
                        role=Role.TOOL,
                        content="[Tool result truncated]",
                        tool_call_id=getattr(
                            msg,
                            "tool_call_id",
                            None,
                        ),
                        name=getattr(msg, "name", None),
                    )
                )
            else:
                compressed.append(msg)

        if len(compressed) <= self._config.max_context_messages:
            return compressed

        # Stage 2: Sliding window — keep system + recent
        system_msgs = [m for m in compressed if self._is_system(m)]
        non_system = [m for m in compressed if not self._is_system(m)]
        window_size = self._config.max_context_messages - len(system_msgs)
        if len(non_system) > window_size:
            non_system = non_system[-window_size:]
        compressed = system_msgs + non_system

        if len(compressed) <= self._config.max_context_messages:
            return compressed

        # Stage 3: Drop tool call/result pairs from middle
        keep_start = max(
            len(system_msgs),
            len(compressed) // 10,
        )
        keep_end = len(compressed) // 2
        compressed = compressed[:keep_start] + compressed[-keep_end:]

        if len(compressed) <= self._config.max_context_messages:
            return compressed

        # Stage 4: Extreme — system + last 2 exchanges
        sys_final = [m for m in compressed if self._is_system(m)]
        tail = [m for m in compressed if not self._is_system(m)]
        return sys_final + tail[-4:]

    def reset(self) -> None:
        """Reset all tracking state — always via Rust backend."""
        self._call_counts.clear()
        self._tool_sequence.clear()
        self._per_tool_counts.clear()
        self._warned_cycles.clear()
        self._search_counts.clear()
        self._blocks = 0
        if self._rust_impl is not None:
            self._rust_impl.reset()

    def _detect_ping_pong(self) -> bool:
        """Detect repeating patterns in tool call sequence."""
        seq = list(self._tool_sequence)
        n = len(seq)
        # Check for period-2 pattern (A-B-A-B)
        for period in (2, 3):
            if n >= period * 2:
                tail = seq[-period * 2 :]
                pattern = tail[:period]
                # One tool with new arguments each time is work, not a cycle
                # (the Rust guard requires two names too).
                if len(set(pattern)) > 1 and all(
                    tail[i] == pattern[i % period] for i in range(len(tail))
                ):
                    return True
        return False

    def _emit_triggered(self, reason_type: str, tool_name: str) -> None:
        """Publish a LOOP_GUARD_TRIGGERED event."""
        if self._bus:
            self._bus.publish(
                EventType.LOOP_GUARD_TRIGGERED,
                {"reason_type": reason_type, "tool": tool_name},
            )


__all__ = [
    "LOOP_STOPPED_ASK",
    "LOOP_STOPPED_NOTE",
    "LoopGuard",
    "LoopGuardConfig",
    "LoopVerdict",
    "is_search_tool",
]
