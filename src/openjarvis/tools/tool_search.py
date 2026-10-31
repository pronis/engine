"""tool_search — load deferred tools, and the scorer that pre-loads them.

Not registered in ``ToolRegistry``: it needs the executor whose tools it
loads, so ``ToolExecutor`` builds it itself when its ``core`` setting is set.
Its canonical capabilities and provenance are in ``security/capabilities.py``,
like ``think`` and ``calculator``.
"""

from __future__ import annotations

import json
import string
from typing import Any, List, Sequence

from openjarvis._rust_bridge import get_rust_module
from openjarvis.core.types import Message, Role, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec, build_tool_descriptions

#: How many tools one ``tool_search`` call loads at most.
SEARCH_LIMIT = 4
#: User messages the pre-load query is read from.
QUERY_MESSAGES = 3

# Words the scorer would otherwise match in almost every description, which
# would pre-load tools for any message. English only; other languages find
# their tool through the list in ``tool_search``'s description.
_STOPWORDS = frozenset(
    """a an and any are as at be but by can do for from have how i if in is it
    its me my of on or please so that the this to us was we what what's when
    where which who why will with you your am i'm it's let's""".split()
)


def user_query(messages: Sequence[Message]) -> str:
    """The text of the last few user messages: what the tools are scored on."""
    users = [m.text for m in messages if m.role == Role.USER and m.text]
    return "\n".join(users[-QUERY_MESSAGES:])


def rank_tools(tools: Sequence[BaseTool], query: str, top_k: int) -> List[BaseTool]:
    """The *top_k* tools whose name and description match *query*, best first.

    Scored with the engine's BM25 (the Rust ``BM25Memory`` that
    ``tools/storage/bm25.py`` wraps), used directly: that wrapper publishes a
    MEMORY_STORE event per document and a MEMORY_RETRIEVE one per query, and the
    trace collector would record the latter as a memory retrieval of the run.
    The scorer returns only positive scores, so a query matching nothing ranks
    nothing.
    """
    terms = [w for w in query.lower().split() if w.strip(string.punctuation)]
    terms = [w for w in terms if w.strip(string.punctuation) not in _STOPWORDS]
    if top_k <= 0 or not tools or not terms:
        return []
    index = get_rust_module().BM25Memory()
    for tool in tools:
        name = tool.spec.name
        text = tool.to_openai_function()["function"]["description"]
        index.store(f"{name.replace('_', ' ')} {text}", name, None)
    hits = json.loads(index.retrieve(" ".join(terms), top_k))
    by_name = {t.spec.name: t for t in tools}
    return [by_name[h["source"]] for h in hits]


class ToolSearchTool(BaseTool):
    """Loads deferred tools by query or name; their schemas follow next turn."""

    tool_id = "tool_search"

    def __init__(self, executor: Any) -> None:
        self._executor = executor

    def available(self) -> bool:
        return bool(self._executor.deferred_tools())

    @property
    def spec(self) -> ToolSpec:
        listing = build_tool_descriptions(self._executor.unloaded_tools(), brief=True)
        return ToolSpec(
            name="tool_search",
            description=(
                "Load tools that are not in your tool list yet. Give a short"
                " query for what you need, or the exact tool names; the tools"
                " you load can be called from your next turn. Tools you can"
                f" load:\n{listing}"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What you want to do, in a few words.",
                    },
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exact names of tools to load.",
                    },
                },
            },
            category="reasoning",
        )

    def execute(self, **params: Any) -> ToolResult:
        ex = self._executor
        pool = {t.spec.name: t for t in ex.deferred_tools()}
        names = params.get("names") or []
        if isinstance(names, str):
            names = [names]
        found = [pool[str(n)] for n in names if str(n) in pool]
        query = str(params.get("query") or "")
        found += [
            t
            for t in rank_tools(list(pool.values()), query, SEARCH_LIMIT)
            if t not in found
        ]
        if not found:
            return ToolResult(
                tool_name="tool_search",
                content="No tool matches. Tools you can load are listed in this"
                " tool's description.",
                success=False,
            )
        for tool in found:
            if tool.spec.name not in ex.loaded:
                ex.loaded.append(tool.spec.name)
        lines = [
            f"{t.spec.name}: {t.to_openai_function()['function']['description']}"
            for t in found
        ]
        return ToolResult(
            tool_name="tool_search",
            content="Loaded; call them from your next turn.\n" + "\n".join(lines),
            success=True,
        )


__all__ = ["SEARCH_LIMIT", "ToolSearchTool", "rank_tools", "user_query"]
