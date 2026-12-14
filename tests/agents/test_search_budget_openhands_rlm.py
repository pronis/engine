"""native_openhands and rlm keep ``agent.search_budget`` (2026-12-14).

Both ran their tool loops without the shared LoopGuard, so a local model could
reword one search 30 times in a turn. The fourth ``web_search`` of a run must not run.
"""

from __future__ import annotations

import json
from typing import Any, List
from unittest.mock import MagicMock

from openjarvis.agents.native_openhands import NativeOpenHandsAgent
from openjarvis.agents.rlm import RLMAgent
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _Search(BaseTool):
    tool_id = "web_search"

    def __init__(self) -> None:
        self.queries: List[str] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="web_search",
            description="Search the web.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        )

    def execute(self, **params: Any) -> ToolResult:
        self.queries.append(params["query"])
        return ToolResult(tool_name="web_search", content="a hit", success=True)


def _reply(content: str = "", tool_calls: list | None = None) -> dict:
    return {
        "content": content,
        "tool_calls": tool_calls or [],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "model": "m",
        "finish_reason": "stop",
    }


def _call(i: int) -> dict:
    return {
        "id": f"c{i}",
        "name": "web_search",
        "arguments": json.dumps({"query": f"reworded {i}"}),
    }


def _engine(*replies: dict) -> MagicMock:
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.side_effect = list(replies)
    return engine


def test_native_openhands_native_calls_in_one_round_stop_at_the_budget():
    tool = _Search()
    engine = _engine(_reply(tool_calls=[_call(i) for i in range(5)]), _reply("done"))
    result = NativeOpenHandsAgent(engine, "m", tools=[tool]).run("find it")
    assert len(tool.queries) == 3
    blocked = [r for r in result.tool_results if not r.success]
    assert len(blocked) == 2 and "Loop guard" in blocked[0].content
    assert result.content == "done"


def test_native_openhands_budget_holds_across_rounds():
    tool = _Search()
    engine = _engine(
        _reply(tool_calls=[_call(0), _call(1)]),
        _reply(tool_calls=[_call(2), _call(3)]),
        _reply("done"),
    )
    NativeOpenHandsAgent(engine, "m", tools=[tool]).run("find it")
    assert tool.queries == ["reworded 0", "reworded 1", "reworded 2"]


def test_native_openhands_text_format_calls_stop_at_the_budget():
    tool = _Search()
    action = 'Action: web_search\nAction Input: {{"query": "q{}"}}'
    engine = _engine(*[_reply(action.format(i)) for i in range(4)], _reply("done"))
    NativeOpenHandsAgent(engine, "m", tools=[tool], max_turns=5).run("find it")
    assert len(tool.queries) == 3


def test_native_openhands_next_run_gets_a_fresh_budget():
    tool = _Search()
    agent = NativeOpenHandsAgent(
        _engine(
            _reply(tool_calls=[_call(i) for i in range(3)]),
            _reply("one"),
            _reply(tool_calls=[_call(9)]),
            _reply("two"),
        ),
        "m",
        tools=[tool],
    )
    agent.run("first")
    agent.run("second")
    assert len(tool.queries) == 4


def test_rlm_repl_tool_calls_stop_at_the_budget():
    tool = _Search()
    code = "\n".join(f"tool_call('web_search', {{'query': 'q{i}'}})" for i in range(5))
    engine = _engine(_reply(f"```python\n{code}\nFINAL('x')\n```"))
    agent = RLMAgent(engine, "m", tools=[tool])
    result = agent.run("find it")
    assert len(tool.queries) == 3
    assert any("Loop guard" in r.content for r in result.tool_results)


def test_rlm_sub_query_tool_calls_stop_at_the_budget():
    tool = _Search()
    engine = _engine(
        _reply(tool_calls=[_call(i) for i in range(5)]), _reply("sub answer")
    )
    agent = RLMAgent(engine, "m", tools=[tool])
    agent._emit_turn_start("find it")
    assert agent._make_sub_query("look") == "sub answer"
    assert len(tool.queries) == 3
