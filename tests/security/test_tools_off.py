"""Talk's tools menu: a tool the owner switched off for a turn is neither offered to
the model nor run if the model names it anyway, and the next turn starts with all on."""

from __future__ import annotations

import contextvars
from typing import Any

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security import talk_scope
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _Tool(BaseTool):
    def __init__(self, name: str) -> None:
        self.tool_id = name
        self.ran = 0

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.tool_id, description=f"{self.tool_id} things.",
                        parameters={"type": "object", "properties": {}})

    def execute(self, **params: Any) -> ToolResult:
        self.ran += 1
        return ToolResult(tool_name=self.tool_id, content="ran", success=True)


@pytest.fixture(autouse=True)
def _all_on():
    talk_scope.begin_tools_off("")
    yield
    talk_scope.begin_tools_off("")


def _offered(executor: ToolExecutor) -> list[str]:
    return [t["function"]["name"] for t in executor.get_openai_tools()]


def test_header_names_are_parsed_and_bounded():
    talk_scope.begin_tools_off(" mail, ,docs,mail ")
    assert talk_scope.tools_off() == frozenset({"mail", "docs"})
    talk_scope.begin_tools_off("x" * 500)
    assert talk_scope.tools_off() == frozenset(), "a name no tool can have is dropped"


def test_an_off_tool_is_not_offered_and_does_not_run():
    mail, docs = _Tool("mail"), _Tool("docs")
    executor = ToolExecutor([mail, docs])
    assert sorted(_offered(executor)) == ["docs", "mail"]
    talk_scope.begin_tools_off("mail")
    assert _offered(executor) == ["docs"]
    assert [s.name for s in executor.available_tools()] == ["docs"]
    result = executor.execute(ToolCall(id="c1", name="mail", arguments="{}"))
    assert result.success is False and "switched off" in result.content
    assert mail.ran == 0
    assert executor.execute(ToolCall(id="c2", name="docs", arguments="{}")).success
    assert docs.ran == 1


def test_off_is_per_turn():
    executor = ToolExecutor([_Tool("mail")])
    turn = contextvars.copy_context()
    turn.run(talk_scope.begin_tools_off, "mail")
    assert turn.run(_offered, executor) == []
    assert _offered(executor) == ["mail"], "another turn's switch leaked into this one"
