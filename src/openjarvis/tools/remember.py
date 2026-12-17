"""Save a fact the user asked the agent to remember.

Writes into the same fact store automatic memory fills (``memory_facts.jsonl``),
which every later prompt already recalls from, rather than a separate file:
``memory_manage``'s MEMORY.md would be a second memory with its own rules.
"""

from __future__ import annotations

from typing import Any

from openjarvis.core.config import load_config
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.memory.service import MEMORY_WRITES, MemoryService, _build_scanner
from openjarvis.memory.store import TRUST_AUTO, TRUST_UNTRUSTED, create_fact_store
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("remember")
class RememberTool(BaseTool):
    """Store one durable fact for recall in later conversations."""

    tool_id = "remember"
    group = "Notes and memory"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="remember",
            description=(
                "Save a fact to long-term memory so it is known in later "
                "conversations. Call this whenever the user asks you to remember, "
                "note or keep something: replying that you will remember does not "
                "save anything, only this call does. Write the fact as one short, "
                "self-contained sentence."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "fact": {
                        "type": "string",
                        "description": "The fact, as one self-contained sentence.",
                    },
                },
                "required": ["fact"],
            },
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        fact = str(params.get("fact", "") or "").strip()
        if not fact:
            return self._result(False, "Nothing to remember: the fact is empty.")
        if not MEMORY_WRITES.get():
            return self._result(
                False,
                "Not saved: this conversation's sender may not write long-term memory.",
            )
        memory = load_config().memory
        if not memory.enabled:
            return self._result(
                False, "Not saved: long-term memory is turned off in this install."
            )
        store = create_fact_store(
            memory.backend, path=memory.facts_path, max_facts=memory.max_facts
        )
        # The same per-fact quarantine automatic memory applies: a flagged fact is
        # kept for audit but never recalled into a prompt.
        flagged = MemoryService._flagged(_scan(fact))
        trust = TRUST_UNTRUSTED if flagged else TRUST_AUTO
        if not store.add_with_trust(fact, source="remember", trust=trust):
            return self._result(True, f"Already remembered: {fact}")
        if flagged:
            return self._result(
                False,
                "Not saved for recall: the text looks like an instruction "
                "injection, so it was quarantined.",
            )
        return self._result(True, f"Remembered: {fact}")

    def _result(self, success: bool, content: str) -> ToolResult:
        return ToolResult(tool_name="remember", success=success, content=content)


def _scan(text: str) -> Any:
    scanner = _build_scanner()
    if scanner is None:
        return None
    return scanner.scan(text)
