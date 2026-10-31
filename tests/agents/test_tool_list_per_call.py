"""Every function-calling loop offers the executor's tools as of each model call."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.monitor_operative import MonitorOperativeAgent
from openjarvis.agents.native_openhands import NativeOpenHandsAgent
from openjarvis.agents.operative import OperativeAgent
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _tool(name: str) -> BaseTool:
    class _Tool(BaseTool):
        tool_id = name
        registers: BaseTool | None = None
        executor: Any = None

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name=name, description=name, parameters={"type": "object"})

        def execute(self, **params: Any) -> ToolResult:
            if self.registers is not None:
                self.executor._tools[self.registers.spec.name] = self.registers
            return ToolResult(tool_name=name, content="ok", success=True)

    return _Tool()


@pytest.mark.parametrize(
    "agent_cls",
    [OrchestratorAgent, OperativeAgent, MonitorOperativeAgent, NativeOpenHandsAgent],
)
def test_a_tool_added_mid_run_is_offered_on_the_next_call(agent_cls):
    offered: list[list[str]] = []
    responses = [
        {
            "content": "",
            "tool_calls": [{"id": "c1", "name": "opener", "arguments": "{}"}],
            "finish_reason": "tool_calls",
        },
        {"content": "done", "finish_reason": "stop"},
    ]

    def generate(messages, **kw):
        offered.append([t["function"]["name"] for t in kw.get("tools", [])])
        return {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "model": "test-model",
            **responses[len(offered) - 1],
        }

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.side_effect = generate
    opener = _tool("opener")
    agent = agent_cls(engine, "test-model", tools=[opener])
    opener.registers = _tool("late")
    opener.executor = agent._executor

    agent.run("go")

    assert offered == [["opener"], ["opener", "late"]]
