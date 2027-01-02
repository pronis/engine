"""A turn the app sends with `use_tool` (its Image button) calls that tool."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from openjarvis.agents._stubs import AgentContext
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _Draw(BaseTool):
    tool_id = "image_generate"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="image_generate",
            description="Make a picture.",
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "size": {"type": "string"},
                },
                "required": ["prompt"],
            },
        )

    def execute(self, **params) -> ToolResult:
        self.prompts.append(params["prompt"])
        return ToolResult(tool_name="image_generate", content="shown", success=True)


class _Note(BaseTool):
    tool_id = "think"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="think",
            description="Think.",
            parameters={
                "type": "object",
                "properties": {"thought": {"type": "string"}},
            },
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="think", content="", success=True)


def _reply(content="", calls=None) -> dict:
    return {
        "content": content,
        "tool_calls": calls or [],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "model": "m",
        "finish_reason": "tool_calls" if calls else "stop",
    }


def _run(engine, use_tool):
    draw = _Draw()
    agent = OrchestratorAgent(engine, "m", tools=[_Note(), draw])
    ctx = AgentContext()
    if use_tool:
        ctx.metadata["use_tool"] = use_tool
    result = agent.run("a cat on a bike", context=ctx)
    return result, draw


PROMPT = '{"prompt": "a cat riding a bicycle, watercolor"}'


def _offered(call) -> list[str]:
    return [t["function"]["name"] for t in call.kwargs.get("tools", [])]


def test_the_first_call_offers_only_that_tool_and_requires_it():
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _reply(calls=[{"id": "c1", "name": "image_generate", "arguments": PROMPT}]),
        _reply("Here it is."),
    ]
    result, draw = _run(engine, "image_generate")

    first, second = engine.generate.call_args_list
    assert _offered(first) == ["image_generate"]
    assert first.kwargs["tool_choice"] == "required"
    # The model wrote the prompt; after the call every tool is back, no forcing.
    assert draw.prompts == ["a cat riding a bicycle, watercolor"]
    assert sorted(_offered(second)) == ["image_generate", "think"]
    assert "tool_choice" not in second.kwargs
    assert result.content == "Here it is."


def test_a_model_that_answers_in_words_still_gets_the_picture_made():
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _reply("I cannot make images."),
        _reply("Here it is."),
    ]
    result, draw = _run(engine, "image_generate")

    # Plain code calls the tool with the person's own words.
    assert draw.prompts == ["a cat on a bike"]
    assert result.content == "Here it is."


def _run_with_picture(*replies, sends=False):
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [_reply(r) for r in replies]
    draw = _Draw()
    draw.sends_attached = lambda: sends
    agent = OrchestratorAgent(engine, "m", tools=[draw])
    ctx = AgentContext()
    ctx.metadata.update(use_tool="image_generate", images=["data:image/png;base64,AA"])
    agent.run("a mind palace from this image", context=ctx)
    return engine, draw


def test_a_picture_in_the_chat_reaches_the_drawing_as_words():
    """The person's own words alone drew a palace unrelated to the picture."""
    engine, draw = _run_with_picture(
        "I can describe one.",
        "A palace with a red circle over the door.",
        "Here it is.",
    )
    assert draw.prompts == ["A palace with a red circle over the door."]
    asked = engine.generate.call_args_list[1].args[0][-1]
    assert asked.images == ["data:image/png;base64,AA"]
    assert asked.content.startswith("a mind palace from this image\n\n")
    # The ask is a side note: the turn goes on from the person's own message.
    later = engine.generate.call_args_list[2].args[0]
    assert "Reply with the prompt only" not in "".join(m.text for m in later)


def test_a_tool_that_hands_over_the_picture_gets_the_persons_own_words():
    engine, draw = _run_with_picture("I can describe one.", "Here it is.", sends=True)
    assert draw.prompts == ["a mind palace from this image"]
    assert engine.generate.call_count == 2  # no extra call to describe the picture


@pytest.mark.parametrize("useless", ["", "x" * 2001])
def test_a_useless_description_falls_back_to_the_persons_words(useless):
    _, draw = _run_with_picture("I can describe one.", useless, "Here it is.")
    assert draw.prompts == ["a mind palace from this image"]


def test_a_named_tool_that_is_missing_ends_the_turn_without_the_model():
    engine = MagicMock(engine_id="mock")
    result, draw = _run(engine, "shell_exec")

    engine.generate.assert_not_called()
    assert draw.prompts == []
    assert result.content == (
        "The shell_exec tool is not available on this computer,"
        " so this message was not sent to the model."
    )
