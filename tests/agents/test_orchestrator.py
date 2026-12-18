"""Tests for the OrchestratorAgent."""

from __future__ import annotations

import contextvars
import threading
import time
from unittest.mock import MagicMock

import pytest

from openjarvis.agents import turn_stop
from openjarvis.agents._stubs import AgentContext
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import Conversation, Message, Role, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _CalculatorStub(BaseTool):
    tool_id = "calculator"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="calculator",
            description="Math calculator.",
            parameters={
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        )

    def execute(self, **params) -> ToolResult:
        expr = params.get("expression", "0")
        try:
            val = eval(expr)  # noqa: S307 — safe in tests
        except Exception as e:
            return ToolResult(tool_name="calculator", content=str(e), success=False)
        return ToolResult(tool_name="calculator", content=str(val), success=True)


class _ThinkStub(BaseTool):
    tool_id = "think"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="think",
            description="Thinking tool.",
            parameters={
                "type": "object",
                "properties": {"thought": {"type": "string"}},
            },
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(
            tool_name="think",
            content=params.get("thought", ""),
            success=True,
        )


def _make_engine_no_tools(content: str = "Final answer.") -> MagicMock:
    """Engine that never returns tool calls."""
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.return_value = {
        "content": content,
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        "model": "test-model",
        "finish_reason": "stop",
    }
    return engine


def _make_engine_with_tool_call(
    tool_name: str = "calculator",
    arguments: str = '{"expression":"2+2"}',
    tool_call_id: str = "call_1",
    final_content: str = "The answer is 4.",
) -> MagicMock:
    """Engine that returns one tool call then a final answer."""
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.side_effect = [
        # First call: tool call
        {
            "content": "",
            "tool_calls": [
                {"id": tool_call_id, "name": tool_name, "arguments": arguments}
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        },
        # Second call: final answer
        {
            "content": final_content,
            "usage": {"prompt_tokens": 15, "completion_tokens": 5, "total_tokens": 20},
            "model": "test-model",
            "finish_reason": "stop",
        },
    ]
    return engine


def _make_engine_multi_tool() -> MagicMock:
    """Engine that calls multiple tools in one turn."""
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.side_effect = [
        {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "name": "calculator",
                    "arguments": '{"expression":"2+2"}',
                },
                {
                    "id": "call_2",
                    "name": "think",
                    "arguments": '{"thought":"thinking..."}',
                },
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        },
        {
            "content": "Done.",
            "usage": {"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23},
            "model": "test-model",
            "finish_reason": "stop",
        },
    ]
    return engine


class _InvalidDecision:
    def __bool__(self):
        raise AssertionError("Governance decisions must not invoke truthiness")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class _BackgroundStub(BaseTool):
    """A tool that only starts work elsewhere, as research's `research` does."""

    tool_id = "background"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="background",
            description="Starts a run.",
            parameters={"type": "object", "properties": {}},
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(
            tool_name="background",
            content="Started; the result arrives in a few minutes.",
            success=True,
            metadata={"ends_turn": True},
        )


class TestToolThatEndsTheTurn:
    """A small model given a turn after `research` started narrated findings the run
    had not produced (2026-10-23); the tool's own words are the reply instead."""

    def test_the_tools_words_are_the_reply_and_the_model_is_not_asked_again(self):
        engine = _make_engine_with_tool_call(
            tool_name="background", arguments="{}", final_content="Invented findings."
        )
        agent = OrchestratorAgent(engine, "test-model", tools=[_BackgroundStub()])
        result = agent.run("Research this.")
        assert result.content == "Started; the result arrives in a few minutes."
        assert result.turns == 1
        assert engine.generate.call_count == 1

    def test_a_round_with_any_other_tool_goes_back_to_the_model(self):
        engine = _make_engine_with_tool_call(final_content="Done.")
        first, final = engine.generate.side_effect
        first["tool_calls"].append(
            {"id": "call_2", "name": "background", "arguments": "{}"}
        )
        engine.generate.side_effect = [first, final]
        agent = OrchestratorAgent(
            engine, "test-model", tools=[_CalculatorStub(), _BackgroundStub()]
        )
        result = agent.run("Calculate and start.")
        assert result.content == "Done."
        assert engine.generate.call_count == 2


class TestOrchestratorAgent:
    def test_agent_id(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model")
        assert agent.agent_id == "orchestrator"

    def test_capability_policy_is_forwarded_to_tool_executor(self):
        policy = MagicMock()
        agent = OrchestratorAgent(
            _make_engine_no_tools(),
            "test-model",
            capability_policy=policy,
        )
        assert agent._executor._capability_policy is policy

    def test_no_tools_single_turn(self):
        engine = _make_engine_no_tools("Hello!")
        agent = OrchestratorAgent(engine, "test-model")
        result = agent.run("Hello")
        assert result.content == "Hello!"
        assert result.turns == 1
        assert result.tool_results == []

    def test_single_tool_call(self):
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("What is 2+2?")
        assert result.content == "The answer is 4."
        assert result.turns == 2
        assert len(result.tool_results) == 1
        assert result.tool_results[0].tool_name == "calculator"
        assert result.tool_results[0].content == "4"

    def test_multiple_tool_calls_same_turn(self):
        engine = _make_engine_multi_tool()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub(), _ThinkStub()],
        )
        result = agent.run("Think and calculate.")
        assert result.content == "Done."
        assert result.turns == 2
        assert len(result.tool_results) == 2

    @pytest.mark.parametrize("parallel", [False, True])
    def test_a_call_repeated_in_one_reply_runs_once(self, parallel):
        ran: list[dict] = []

        class _Counting(_CalculatorStub):
            def execute(self, **params) -> ToolResult:
                ran.append(params)
                return super().execute(**params)

        engine = MagicMock()
        engine.engine_id = "mock"
        calc = "calculator"
        engine.generate.side_effect = [
            {
                "content": "",
                "tool_calls": [
                    {"id": "a", "name": calc, "arguments": '{"expression": "2+2"}'},
                    # The same arguments spelled differently are still a repeat.
                    {"id": "b", "name": calc, "arguments": '{"expression":"2+2"}'},
                    {"id": "c", "name": calc, "arguments": '{"expression":"3+3"}'},
                ],
                "usage": {},
                "finish_reason": "tool_calls",
            },
            {"content": "Done.", "usage": {}, "finish_reason": "stop"},
        ]
        agent = OrchestratorAgent(
            engine, "test-model", tools=[_Counting()], parallel_tools=parallel
        )
        result = agent.run("Add.")
        assert sorted(p["expression"] for p in ran) == ["2+2", "3+3"]
        sent = engine.generate.call_args_list[1].args[0]
        tool_msgs = {m.tool_call_id: m.content for m in sent if m.role == Role.TOOL}
        assert tool_msgs["a"] == "4" and tool_msgs["c"] == "6"
        assert "already in this reply" in tool_msgs["b"]
        assert result.content == "Done."

    def test_with_context_conversation(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model")
        conv = Conversation()
        conv.add(Message(role=Role.SYSTEM, content="Be helpful."))
        ctx = AgentContext(conversation=conv)
        agent.run("Hi", context=ctx)
        call_args = engine.generate.call_args
        messages = call_args[0][0]
        assert len(messages) == 2
        assert messages[0].role == Role.SYSTEM

    def test_tools_passed_to_engine(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        agent.run("Hello")
        call_kwargs = engine.generate.call_args[1]
        assert "tools" in call_kwargs
        assert len(call_kwargs["tools"]) == 1

    def test_no_tools_no_tools_kwarg(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model")
        agent.run("Hello")
        call_kwargs = engine.generate.call_args[1]
        assert "tools" not in call_kwargs

    def test_max_turns_exceeded(self):
        """When the engine keeps returning tool calls, stop after max_turns."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = {
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "calculator", "arguments": '{"expression":"1+1"}'}
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        }
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            max_turns=3,
        )
        result = agent.run("Loop forever")
        assert result.turns == 3
        assert result.metadata.get("max_turns_exceeded") is True

    def test_unknown_tool_in_response(self):
        engine = _make_engine_with_tool_call(
            tool_name="unknown_tool",
            arguments="{}",
            final_content="Handled.",
        )
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("Use unknown tool")
        assert result.content == "Handled."
        assert len(result.tool_results) == 1
        assert result.tool_results[0].success is False

    def test_temperature_passthrough(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model", temperature=0.1)
        agent.run("Hello")
        call_kwargs = engine.generate.call_args[1]
        assert call_kwargs["temperature"] == 0.1

    def test_max_tokens_passthrough(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model", max_tokens=256)
        agent.run("Hello")
        call_kwargs = engine.generate.call_args[1]
        assert call_kwargs["max_tokens"] == 256

    def test_event_bus_agent_events(self):
        bus = EventBus(record_history=True)
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model", bus=bus)
        agent.run("Hello")
        event_types = [e.event_type for e in bus.history]
        assert EventType.AGENT_TURN_START in event_types
        assert EventType.AGENT_TURN_END in event_types

    def test_event_bus_inference_events(self):
        """INFERENCE_START/END are now published by InstrumentedEngine,
        not by agents directly.  Agent tests verify agent-level events."""
        bus = EventBus(record_history=True)
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model", bus=bus)
        agent.run("Hello")
        event_types = [e.event_type for e in bus.history]
        assert EventType.AGENT_TURN_START in event_types
        assert EventType.AGENT_TURN_END in event_types

    def test_event_bus_tool_events(self):
        bus = EventBus(record_history=True)
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            bus=bus,
        )
        agent.run("Calc 2+2")
        event_types = [e.event_type for e in bus.history]
        assert EventType.TOOL_CALL_START in event_types
        assert EventType.TOOL_CALL_END in event_types

    def test_messages_accumulate(self):
        """After tool call, messages include assistant + tool messages."""
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        agent.run("What is 2+2?")
        # Second call should include accumulated messages
        second_call = engine.generate.call_args_list[1]
        messages = second_call[0][0]
        roles = [m.role for m in messages]
        assert Role.ASSISTANT in roles
        assert Role.TOOL in roles

    def test_tool_message_has_tool_call_id(self):
        engine = _make_engine_with_tool_call(tool_call_id="abc123")
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        agent.run("What is 2+2?")
        second_call = engine.generate.call_args_list[1]
        messages = second_call[0][0]
        tool_msgs = [m for m in messages if m.role == Role.TOOL]
        assert len(tool_msgs) == 1
        assert tool_msgs[0].tool_call_id == "abc123"

    def test_no_bus_works(self):
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("What is 2+2?")
        assert result.content == "The answer is 4."

    def test_empty_tools_list(self):
        engine = _make_engine_no_tools()
        agent = OrchestratorAgent(engine, "test-model", tools=[])
        result = agent.run("Hello")
        assert result.content == "Final answer."

    def test_three_turn_conversation(self):
        """Engine calls a tool twice before answering."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "name": "calculator",
                        "arguments": '{"expression":"2+2"}',
                    }
                ],
                "usage": {
                    "prompt_tokens": 5,
                    "completion_tokens": 3,
                    "total_tokens": 8,
                },
                "model": "test-model",
                "finish_reason": "tool_calls",
            },
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c2",
                        "name": "calculator",
                        "arguments": '{"expression":"4*3"}',
                    }
                ],
                "usage": {
                    "prompt_tokens": 15,
                    "completion_tokens": 3,
                    "total_tokens": 18,
                },
                "model": "test-model",
                "finish_reason": "tool_calls",
            },
            {
                "content": "2+2=4, 4*3=12",
                "usage": {
                    "prompt_tokens": 25,
                    "completion_tokens": 5,
                    "total_tokens": 30,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
        ]
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("Calculate")
        assert result.turns == 3
        assert len(result.tool_results) == 2
        assert result.tool_results[0].content == "4"
        assert result.tool_results[1].content == "12"

    def test_tool_result_latency_tracked(self):
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("What is 2+2?")
        assert result.tool_results[0].latency_seconds >= 0

    def test_max_turns_1(self):
        """With max_turns=1 and a tool call, should stop after 1 turn."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = {
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "calculator", "arguments": '{"expression":"1"}'}
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        }
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            max_turns=1,
        )
        result = agent.run("Calc")
        assert result.turns == 1
        assert result.metadata.get("max_turns_exceeded") is True

    def test_agent_turn_end_data_no_tools(self):
        bus = EventBus(record_history=True)
        engine = _make_engine_no_tools("reply")
        agent = OrchestratorAgent(engine, "test-model", bus=bus)
        agent.run("Hi")
        end = [e for e in bus.history if e.event_type == EventType.AGENT_TURN_END][0]
        assert end.data["turns"] == 1
        assert end.data["content_length"] == 5

    def test_result_content_on_max_turns(self):
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = {
            "content": "partial",
            "tool_calls": [
                {"id": "c1", "name": "calculator", "arguments": '{"expression":"1"}'}
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        }
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            max_turns=2,
        )
        result = agent.run("Calc")
        # Should use the partial content if available
        assert result.content == "partial"


class TestOrchestratorStructuredMode:
    """Tests for the structured (THOUGHT/TOOL/INPUT/FINAL_ANSWER) mode."""

    def test_structured_mode_final_answer(self):
        """Structured mode should parse FINAL_ANSWER: correctly."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = {
            "content": "THOUGHT: Easy question.\nFINAL_ANSWER: Paris",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "model": "test-model",
            "finish_reason": "stop",
        }
        agent = OrchestratorAgent(
            engine,
            "test-model",
            mode="structured",
        )
        result = agent.run("What is the capital of France?")
        assert result.content == "Paris"
        assert result.turns == 1
        assert result.tool_results == []

    def test_structured_mode_tool_call(self):
        """Parse TOOL:/INPUT:, execute tool, return final answer."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [
            {
                "content": (
                    "THOUGHT: Need to calculate.\n"
                    "TOOL: calculator\n"
                    'INPUT: {"expression":"2+2"}'
                ),
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
            {
                "content": ("THOUGHT: Got 4.\nFINAL_ANSWER: The answer is 4."),
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
        ]
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            mode="structured",
        )
        result = agent.run("What is 2+2?")
        assert result.content == "The answer is 4."
        assert result.turns == 2
        assert len(result.tool_results) == 1
        assert result.tool_results[0].tool_name == "calculator"
        assert result.tool_results[0].content == "4"

    def test_structured_mode_enriched_descriptions(self):
        """Structured mode system prompt should contain enriched tool descriptions."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = {
            "content": "FINAL_ANSWER: ok",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "model": "test-model",
            "finish_reason": "stop",
        }
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            mode="structured",
        )
        agent.run("Hello")
        call_args = engine.generate.call_args
        messages = call_args[0][0]
        system_msg = messages[0].content
        assert "### calculator" in system_msg
        assert "expression" in system_msg


class TestOrchestratorParallelTools:
    """Tests for parallel tool execution."""

    def test_parallel_tool_execution(self):
        """Multiple tool calls execute in parallel and return in correct order."""

        class _SlowTool(BaseTool):
            tool_id = "slow"

            @property
            def spec(self) -> ToolSpec:
                return ToolSpec(
                    name="slow",
                    description="Slow tool.",
                    parameters={
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                    },
                )

            def execute(self, **params) -> ToolResult:
                time.sleep(0.1)  # Simulate slow operation
                return ToolResult(
                    tool_name="slow",
                    content=f"result_{params.get('id', '')}",
                    success=True,
                )

        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [
            {
                "content": "",
                "tool_calls": [
                    {"id": "c1", "name": "slow", "arguments": '{"id":"1"}'},
                    {"id": "c2", "name": "slow", "arguments": '{"id":"2"}'},
                    {"id": "c3", "name": "slow", "arguments": '{"id":"3"}'},
                ],
                "usage": {
                    "prompt_tokens": 5,
                    "completion_tokens": 3,
                    "total_tokens": 8,
                },
                "model": "test-model",
                "finish_reason": "tool_calls",
            },
            {
                "content": "All done.",
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 3,
                    "total_tokens": 23,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
        ]

        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_SlowTool()],
            parallel_tools=True,
        )
        t0 = time.time()
        result = agent.run("Do things")
        elapsed = time.time() - t0

        assert result.content == "All done."
        assert len(result.tool_results) == 3
        # Results should be in original order
        assert result.tool_results[0].content == "result_1"
        assert result.tool_results[1].content == "result_2"
        assert result.tool_results[2].content == "result_3"
        # Should be parallel — 3 tools at 0.1s each should take < 0.25s, not 0.3s+
        assert elapsed < 0.25

    def test_sequential_tool_execution(self):
        """parallel_tools=False runs tools sequentially."""
        engine = _make_engine_multi_tool()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub(), _ThinkStub()],
            parallel_tools=False,
        )
        result = agent.run("Do things")
        assert result.content == "Done."
        assert len(result.tool_results) == 2

    def test_single_tool_call_no_parallel(self):
        """Single tool call should not use parallel path even if parallel_tools=True."""
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            parallel_tools=True,
        )
        result = agent.run("What is 2+2?")
        assert result.content == "The answer is 4."


class TestOrchestratorGovernanceHook:
    """Tests for the optional before_tool_call governance hook."""

    def test_no_hook_runs_tool_normally(self):
        """Without a hook, tool execution is unchanged."""
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
        )
        result = agent.run("What is 2+2?")
        assert result.content == "The answer is 4."
        assert result.tool_results[0].success is True
        assert result.tool_results[0].content == "4"

    def test_hook_returning_true_allows_tool(self):
        """Hook returning True allows the tool to execute normally."""
        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            before_tool_call=lambda name, args: True,
        )
        result = agent.run("What is 2+2?")
        assert result.tool_results[0].success is True
        assert result.tool_results[0].content == "4"

    def test_hook_returning_false_blocks_tool(self):
        """Hook returning False injects a denial; the tool is never executed."""
        executed = []

        class _TrackedCalculator(_CalculatorStub):
            def execute(self, **params) -> ToolResult:
                executed.append(params)
                return super().execute(**params)

        engine = _make_engine_with_tool_call()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_TrackedCalculator()],
            before_tool_call=lambda name, args: False,
        )
        result = agent.run("What is 2+2?")
        assert executed == [], "tool must not be called when hook returns False"
        assert result.tool_results[0].success is False
        assert "[Governance]" in result.tool_results[0].content

    def test_hook_receives_correct_tool_name_and_args(self):
        """The hook is called with the exact tool name and parsed argument dict."""
        calls: list[tuple] = []

        def _hook(name: str, args: dict) -> bool:
            calls.append((name, args))
            return True

        engine = _make_engine_with_tool_call(
            tool_name="calculator",
            arguments='{"expression":"3*7"}',
        )
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_CalculatorStub()],
            before_tool_call=_hook,
        )
        agent.run("Calculate")
        assert len(calls) == 1
        assert calls[0][0] == "calculator"
        assert calls[0][1] == {"expression": "3*7"}

    def test_hook_denial_in_parallel_mode(self):
        """Hook returning False blocks tools in the parallel execution path."""
        executed = []

        class _TrackedCalculator(_CalculatorStub):
            def execute(self, **params) -> ToolResult:
                executed.append(params)
                return super().execute(**params)

        engine = _make_engine_multi_tool()
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_TrackedCalculator(), _ThinkStub()],
            parallel_tools=True,
            before_tool_call=lambda name, args: False,
        )
        result = agent.run("Think and calculate.")
        assert executed == [], "no tool must execute when hook denies"
        assert len(result.tool_results) == 2
        assert all(not tr.success for tr in result.tool_results)
        assert all("[Governance]" in tr.content for tr in result.tool_results)

    def test_hook_denial_in_structured_mode(self):
        """Hook returning False blocks a tool in structured (ReAct) mode."""
        executed = []

        class _TrackedCalculator(_CalculatorStub):
            def execute(self, **params) -> ToolResult:
                executed.append(params)
                return super().execute(**params)

        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [
            {
                "content": (
                    "THOUGHT: Need to calculate.\n"
                    "TOOL: calculator\n"
                    'INPUT: {"expression":"2+2"}'
                ),
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
            {
                "content": "THOUGHT: Blocked.\nFINAL_ANSWER: Could not calculate.",
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                },
                "model": "test-model",
                "finish_reason": "stop",
            },
        ]
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=[_TrackedCalculator()],
            mode="structured",
            before_tool_call=lambda name, args: False,
        )
        result = agent.run("What is 2+2?")
        assert executed == [], "tool must not execute when hook denies"
        assert len(result.tool_results) == 1
        assert result.tool_results[0].success is False
        assert "[Governance]" in result.tool_results[0].content

    def test_hook_exception_fails_closed_without_aborting_agent(self):
        """A broken policy integration denies the call instead of crashing."""
        executed = []

        class _TrackedCalculator(_CalculatorStub):
            def execute(self, **params) -> ToolResult:
                executed.append(params)
                return super().execute(**params)

        def _broken_hook(name: str, args: dict) -> bool:
            raise RuntimeError("policy service unavailable")

        agent = OrchestratorAgent(
            _make_engine_with_tool_call(),
            "test-model",
            tools=[_TrackedCalculator()],
            before_tool_call=_broken_hook,
        )

        result = agent.run("What is 2+2?")

        assert result.content == "The answer is 4."
        assert executed == []
        assert result.tool_results[0].success is False
        assert "governance check failed" in result.tool_results[0].content

    def test_parallel_hook_callbacks_are_serialized(self):
        """Policy callbacks run deterministically before parallel tool work."""
        state_lock = threading.Lock()
        active_callbacks = 0
        overlapped = False
        callback_threads: list[int] = []
        caller_thread = threading.get_ident()

        def _stateful_hook(name: str, args: dict) -> bool:
            nonlocal active_callbacks, overlapped
            with state_lock:
                active_callbacks += 1
                overlapped = overlapped or active_callbacks > 1
                callback_threads.append(threading.get_ident())
            time.sleep(0.03)
            with state_lock:
                active_callbacks -= 1
            return True

        agent = OrchestratorAgent(
            _make_engine_multi_tool(),
            "test-model",
            tools=[_CalculatorStub(), _ThinkStub()],
            parallel_tools=True,
            before_tool_call=_stateful_hook,
        )

        result = agent.run("Think and calculate.")

        assert all(tool_result.success for tool_result in result.tool_results)
        assert overlapped is False
        assert callback_threads == [caller_thread, caller_thread]

    def test_parallel_hook_failure_denies_only_that_call(self):
        """One failed decision cannot abort other calls in the same batch."""

        def _partially_broken_hook(name: str, args: dict) -> bool:
            if name == "calculator":
                raise RuntimeError("policy service unavailable")
            return True

        agent = OrchestratorAgent(
            _make_engine_multi_tool(),
            "test-model",
            tools=[_CalculatorStub(), _ThinkStub()],
            parallel_tools=True,
            before_tool_call=_partially_broken_hook,
        )

        result = agent.run("Think and calculate.")

        assert result.tool_results[0].success is False
        assert "governance check failed" in result.tool_results[0].content
        assert result.tool_results[1].success is True

    def test_non_object_arguments_fail_closed(self):
        """The documented dict callback never receives a list or scalar."""
        calls = []

        def _hook(name: str, args: dict) -> bool:
            calls.append((name, args))
            return True

        agent = OrchestratorAgent(
            _make_engine_with_tool_call(arguments='["2+2"]'),
            "test-model",
            tools=[_CalculatorStub()],
            before_tool_call=_hook,
        )

        result = agent.run("What is 2+2?")

        assert calls == []
        assert result.tool_results[0].success is False
        assert "not an object" in result.tool_results[0].content


class _SlowStub(BaseTool):
    tool_id = "slow"

    def __init__(self, during=lambda: None) -> None:
        self.calls = 0
        self.seen_turn = None
        self._during = during

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="slow",
            description="Runs and is stopped.",
            parameters={"type": "object", "properties": {}},
        )

    def execute(self, **params) -> ToolResult:
        self.calls += 1
        self.seen_turn = turn_stop.TURN.get()
        self._during()
        return ToolResult(tool_name="slow", content="ran", success=True)


def _tool_step(*names: str) -> dict:
    return {
        "content": "",
        "usage": {},
        "tool_calls": [
            {"id": f"call_{i}", "name": name, "arguments": f'{{"n": {i}}}'}
            for i, name in enumerate(names)
        ],
    }


class TestStoppedTurn:
    """Stop is meant to stop everything the turn started, and the agent runs in a
    worker thread a hang-up never reaches."""

    def _run(self, agent) -> tuple:
        ctx = contextvars.copy_context()
        ctx.run(turn_stop.begin, "turn")
        return ctx.run(agent.run, "Go.")

    def test_no_model_call_after_a_stop(self):
        ctx = contextvars.copy_context()
        ctx.run(turn_stop.begin, "turn")
        turn_stop.stop("turn")
        engine = _make_engine_with_tool_call(final_content="Done.")
        result = ctx.run(
            OrchestratorAgent(engine, "test-model", tools=[_CalculatorStub()]).run,
            "Go.",
        )
        assert result.metadata["stopped"] is True
        assert result.content == ""
        assert engine.generate.call_count == 0

    def test_a_tool_the_stopped_model_asked_for_never_runs(self):
        tool = _SlowStub()
        engine = MagicMock()
        engine.engine_id = "mock"

        def generate(*args, **kwargs):
            turn_stop.stop("turn")
            return _tool_step("slow")

        engine.generate.side_effect = generate
        result = self._run(OrchestratorAgent(engine, "test-model", tools=[tool]))
        assert tool.calls == 0
        assert result.metadata["stopped"] is True

    def test_the_rest_of_a_round_is_dropped(self):
        tool = _SlowStub(during=lambda: turn_stop.stop("turn"))
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.return_value = _tool_step("slow", "slow")
        result = self._run(
            OrchestratorAgent(engine, "test-model", tools=[tool], parallel_tools=False)
        )
        assert tool.calls == 1
        assert result.metadata["stopped"] is True
        assert engine.generate.call_count == 1

    def test_a_stopped_round_of_ending_tools_is_not_the_reply(self):
        tool = _BackgroundStub()
        real = tool.execute

        def execute(**params):
            turn_stop.stop("turn")
            return real(**params)

        tool.execute = execute
        engine = _make_engine_with_tool_call(tool_name="background", arguments="{}")
        result = self._run(OrchestratorAgent(engine, "test-model", tools=[tool]))
        assert result.content == ""
        assert result.metadata["stopped"] is True

    def test_a_call_cut_by_the_stop_is_not_a_failure(self):
        engine = MagicMock()
        engine.engine_id = "mock"

        def generate(*args, **kwargs):
            turn_stop.stop("turn")
            raise RuntimeError("499 stopped")

        engine.generate.side_effect = generate
        result = self._run(OrchestratorAgent(engine, "test-model"))
        assert result.metadata["stopped"] is True

    def test_another_failure_still_raises(self):
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = RuntimeError("down")
        with pytest.raises(RuntimeError):
            self._run(OrchestratorAgent(engine, "test-model"))

    def test_tools_in_a_parallel_round_see_the_turn(self):
        tool = _SlowStub()
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [
            _tool_step("slow", "slow"),
            {"content": "Done.", "usage": {}},
        ]
        self._run(OrchestratorAgent(engine, "test-model", tools=[tool]))
        assert tool.calls == 2
        assert tool.seen_turn is not None


def test_a_cut_registered_after_the_stop_runs_at_once():
    cuts = []

    def after() -> None:
        turn_stop.begin("late")
        turn_stop.stop("late")
        turn_stop.on_stop(lambda: cuts.append("cut"))

    contextvars.copy_context().run(after)
    assert cuts == ["cut"]


def test_stop_cuts_what_the_turn_registered_once():
    cuts = []

    def before() -> None:
        turn_stop.begin("early")
        turn_stop.on_stop(lambda: cuts.append("cut"))

    contextvars.copy_context().run(before)
    assert turn_stop.stop("early") is True
    assert turn_stop.stop("early") is True
    assert cuts == ["cut"]
    assert turn_stop.stop("unknown") is False


class _LoopingEngine:
    """Asks for a tool on every call that offers tools; answers when none offered."""

    engine_id = "mock"

    def __init__(self, wrap_up=None, fail_wrap_up=False):
        self.calls: list[dict] = []
        self._wrap_up = wrap_up
        self._fail = fail_wrap_up

    def generate(self, messages, **kw):
        self.calls.append({"messages": list(messages), "tools": kw.get("tools")})
        if not kw.get("tools"):
            if self._fail:
                raise RuntimeError("engine down")
            return {
                "content": self._wrap_up,
                "usage": {"prompt_tokens": 7, "completion_tokens": 2},
                "finish_reason": "stop",
            }
        return {
            "content": "",
            "tool_calls": [
                {"id": "c", "name": "calculator", "arguments": '{"expression":"1"}'}
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            "finish_reason": "tool_calls",
        }


class TestMaxTurnsStillAnswers:
    def _agent(self, engine):
        return OrchestratorAgent(
            engine, "m", tools=[_CalculatorStub()], max_turns=2
        )

    def test_last_call_offers_no_tools_and_its_text_is_the_answer(self):
        engine = _LoopingEngine(wrap_up="Nothing found for today; one event at 9.")
        result = self._agent(engine).run("planning today?")
        assert result.content == "Nothing found for today; one event at 9."
        assert result.metadata["max_turns_exceeded"] is True
        assert result.turns == 2
        assert len(engine.calls) == 3
        assert not engine.calls[-1]["tools"]
        assert result.metadata["completion_tokens"] == 3 + 3 + 2
        # the tool results reach the wrap-up call
        assert any(m.role == Role.TOOL for m in engine.calls[-1]["messages"])

    def test_wrap_up_does_not_hide_model_consent_failure(self):
        from openjarvis.engine._base import ModelConsentError

        engine = _LoopingEngine()
        original = engine.generate

        def generate(messages, **kwargs):
            if "tools" not in kwargs:
                raise ModelConsentError("expired")
            return original(messages, **kwargs)

        engine.generate = generate
        agent = self._agent(engine)
        with pytest.raises(ModelConsentError, match="expired"):
            agent.run("test")

    def test_failed_wrap_up_keeps_the_bare_notice(self):
        engine = _LoopingEngine(fail_wrap_up=True)
        result = self._agent(engine).run("x")
        assert result.content == "Maximum turns reached without a final answer."
        assert result.metadata["max_turns_exceeded"] is True

    def test_a_stop_during_the_wrap_up_discards_its_answer(self):
        engine = _LoopingEngine(wrap_up="late answer")
        agent = self._agent(engine)
        ctx = contextvars.copy_context()
        ctx.run(turn_stop.begin, "turn")
        orig = engine.generate

        def stop_in_wrap_up(messages, **kw):
            out = orig(messages, **kw)
            if not kw.get("tools"):
                turn_stop.stop("turn")
            return out

        engine.generate = stop_in_wrap_up
        result = ctx.run(agent.run, "x")
        assert result.metadata["stopped"] is True
        assert result.content == ""


def test_chat_request_reaches_the_model_with_todays_date(monkeypatch):
    """Real path: builder -> BaseAgent._build_messages -> engine.generate."""
    from datetime import datetime, timezone

    from openjarvis.prompt import builder as mod
    from openjarvis.prompt import time_context

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 5, 8, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(time_context, "datetime", _Clock)
    engine = _make_engine_no_tools("ok")
    agent = OrchestratorAgent(
        engine, "m", prompt_builder=mod.SystemPromptBuilder(agent_template="Hi.")
    )
    agent.run("what is my planning today?")
    system = engine.generate.call_args[0][0][0]
    assert system.role == Role.SYSTEM
    assert "Thursday 2026-11-05" in system.text


    @pytest.mark.parametrize(
        "decision",
        [
            "deny",
            "BLOCK",
            {"decision": "block"},
            1,
            object(),
            None,
            False,
            0,
            "",
            [],
            _InvalidDecision(),
        ],
        ids=[
            "str-deny",
            "str-block",
            "dict",
            "int",
            "object",
            "none",
            "false",
            "zero",
            "empty-string",
            "empty-list",
            "bad-bool",
        ],
    )
    @pytest.mark.parametrize("execution_mode", ["serial", "parallel", "structured"])
    def test_non_bool_truthy_return_fails_closed(
        self, decision, execution_mode, caplog
    ):
        """Every dispatch path denies non-True decisions before tool side effects."""
        engine = (
            _make_engine_multi_tool()
            if execution_mode == "parallel"
            else _make_engine_with_tool_call()
        )
        if execution_mode == "structured":
            engine.generate.side_effect = [
                {
                    "content": (
                        "THOUGHT: Calculate.\nTOOL: calculator\n"
                        'INPUT: {"expression":"2+2"}'
                    )
                },
                {"content": "FINAL_ANSWER: Blocked."},
            ]
        tools = [_CalculatorStub(), _ThinkStub()]
        for tool in tools:
            tool.execute = MagicMock(wraps=tool.execute)
        agent = OrchestratorAgent(
            engine,
            "test-model",
            tools=tools,
            mode="structured" if execution_mode == "structured" else "function_calling",
            parallel_tools=execution_mode == "parallel",
            before_tool_call=lambda name, args: decision,
        )

        result = agent.run("What is 2+2?")

        assert len(result.tool_results) == (2 if execution_mode == "parallel" else 1)
        assert all(
            not tr.success and "[Governance]" in tr.content
            for tr in result.tool_results
        )
        for tool in tools:
            tool.execute.assert_not_called()
        assert ("hook returned non-bool" in caplog.text) == (type(decision) is not bool)


class TestOrchestratorLoopGuardPerRun:
    """A server reuses one agent for many requests; loop detection must not
    carry identical tool calls over from earlier, unrelated runs."""

    def test_same_tool_call_allowed_across_separate_runs(self):
        tool_turn = {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "name": "calculator",
                    "arguments": '{"expression":"2+2"}',
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            "model": "test-model",
            "finish_reason": "tool_calls",
        }
        final_turn = {
            "content": "The answer is 4.",
            "usage": {"prompt_tokens": 15, "completion_tokens": 5, "total_tokens": 20},
            "model": "test-model",
            "finish_reason": "stop",
        }
        runs = 5  # more than LoopGuardConfig.max_identical_calls (3)
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.generate.side_effect = [tool_turn, final_turn] * runs
        agent = OrchestratorAgent(engine, "test-model", tools=[_CalculatorStub()])
        assert agent._loop_guard is not None

        for _ in range(runs):
            result = agent.run("What is 2+2?")
            assert result.tool_results[0].success is True
            assert result.tool_results[0].content == "4"


class _GatedCalculator(_CalculatorStub):
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="calculator", description="Math calculator.",
            parameters={"type": "object", "properties": {}},
            requires_confirmation=True,
        )


def test_a_refused_card_ends_the_talk_turn_with_an_answer():
    """Talk's agent stops at the owner's refusal and asks why (2026-12-14)."""
    from openjarvis.tools._stubs import REFUSED_ASK

    asked: list[str] = []
    engine = _LoopingEngine(wrap_up="I wanted to add 1. Why did you refuse?")
    agent = OrchestratorAgent(
        engine, "m", tools=[_GatedCalculator()], max_turns=10,
        interactive=True, confirm_callback=lambda p: asked.append(p) or False,
    )
    result = agent.run("add one")
    assert len(asked) == 1
    assert len(engine.calls) == 2  # one tool round, then the no-tools answer
    assert not engine.calls[-1]["tools"]
    assert engine.calls[-1]["messages"][-1].content == REFUSED_ASK
    assert result.content == "I wanted to add 1. Why did you refuse?"
    assert result.metadata["max_turns_exceeded"] is False
