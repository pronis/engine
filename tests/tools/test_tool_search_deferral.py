"""``[tools] core``: deferred tools, ``tool_search`` and the BM25 pre-load."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.config import load_config
from openjarvis.core.types import Message, Role, ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

DESCRIPTIONS = {
    "think": "A scratchpad to reason step by step.",
    "calendar_get_events_today": "List the events on the user's calendar today.",
    "calendar_add_event": "Add an event to the user's calendar. Needs a title.",
    "contacts_find": "Find a contact by name and return the phone number.",
    "get_weather": "Get the weather forecast for a city.",
}


class _Fake(BaseTool):
    def __init__(
        self, name: str, *, connected: bool = True, confirm: bool = False
    ) -> None:
        self.tool_id = name
        self.connected = connected
        self.confirm = confirm
        self.calls = 0

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=DESCRIPTIONS.get(self.tool_id, "Does a thing."),
            parameters={"type": "object", "properties": {}},
            requires_confirmation=self.confirm,
        )

    def available(self) -> bool:
        return self.connected

    def execute(self, **params: Any) -> ToolResult:
        self.calls += 1
        return ToolResult(tool_name=self.tool_id, content="ran", success=True)


def _tools(**flags: Any) -> list[_Fake]:
    return [_Fake(name, **flags) for name in DESCRIPTIONS]


def _user(text: str) -> list[Message]:
    return [
        Message(role=Role.SYSTEM, content="You are helpful."),
        Message(role=Role.USER, content=text),
    ]


def _names(openai_tools: list[dict]) -> list[str]:
    return [t["function"]["name"] for t in openai_tools]


def _search(executor: ToolExecutor, **arguments: Any) -> ToolResult:
    return executor.execute(
        ToolCall(id="s1", name="tool_search", arguments=json.dumps(arguments))
    )


def _tool_search_description(openai_tools: list[dict]) -> str:
    (entry,) = [t for t in openai_tools if t["function"]["name"] == "tool_search"]
    return entry["function"]["description"]


def test_a_matching_message_preloads_the_calendar_tools():
    executor = ToolExecutor(_tools(), core=["think"])
    offered = _names(executor.get_openai_tools(_user("what's on my calendar today")))
    assert offered, "nothing offered"
    assert offered[0] == "think"
    assert {"calendar_get_events_today", "calendar_add_event"} <= set(offered)
    assert "contacts_find" not in offered and "get_weather" not in offered
    assert offered[-1] == "tool_search"
    assert len(offered) == len(set(offered))


def test_a_miss_is_found_through_tool_search():
    executor = ToolExecutor(_tools(), core=["think"])
    first = executor.get_openai_tools(_user("am I free Thursday?"))
    assert _names(first) == ["think", "tool_search"]
    listing = _tool_search_description(first)
    assert (
        "calendar_get_events_today: List the events on the user's calendar today."
        in listing
    )
    assert "calendar_add_event: Add an event to the user's calendar." in listing
    assert "Needs a title" not in listing  # one sentence per tool

    result = _search(executor, query="calendar events")
    assert result.success is True
    assert "calendar_get_events_today" in result.content

    second = _names(executor.get_openai_tools(_user("am I free Thursday?")))
    assert {"calendar_get_events_today", "calendar_add_event"} <= set(second)
    assert second[-1] == "tool_search"
    assert len(second) == len(set(second))
    # What is loaded leaves the list; what is not stays.
    listing = _tool_search_description(
        executor.get_openai_tools(_user("am I free Thursday?"))
    )
    assert "calendar_add_event:" not in listing and "contacts_find:" in listing


def test_tool_search_loads_by_exact_name_and_rejects_unknown_names():
    executor = ToolExecutor(_tools(), core=["think"])
    executor.get_openai_tools(_user("hello"))
    result = _search(executor, names=["get_weather"])
    assert result.success is True
    assert "get_weather" in _names(executor.get_openai_tools(_user("hello")))
    assert _search(executor, names=["no_such_tool"]).success is False


def test_empty_core_sends_exactly_todays_list():
    tools = _tools()
    tools[2].connected = False
    executor = ToolExecutor(tools)
    expected = [t.to_openai_function() for t in tools if t.available()]
    assert len(expected) == len(tools) - 1
    assert executor.get_openai_tools() == expected
    assert executor.get_openai_tools(_user("what's on my calendar today")) == expected
    assert "tool_search" not in _names(expected)
    assert [s.name for s in executor.available_tools()] == _names(expected)


def test_preload_zero_preloads_nothing_but_tool_search_still_works():
    executor = ToolExecutor(_tools(), core=["think"], preload=0)
    offered = _names(executor.get_openai_tools(_user("what's on my calendar today")))
    assert offered == ["think", "tool_search"]
    assert _search(executor, query="calendar").success is True
    after = _names(executor.get_openai_tools(_user("what's on my calendar today")))
    assert "calendar_get_events_today" in after


def test_preload_is_capped_and_needs_a_match():
    executor = ToolExecutor(_tools(), core=["think"], preload=1)
    offered = _names(executor.get_openai_tools(_user("calendar")))
    assert len(offered) == 3  # think, one calendar tool, tool_search
    # Words in every description (stopwords) match nothing worth sending.
    assert _names(executor.get_openai_tools(_user("what is the a"))) == [
        "think",
        "tool_search",
    ]
    assert _names(executor.get_openai_tools()) == ["think", "tool_search"]


def test_tool_search_is_absent_when_no_deferred_tool_is_available():
    tools = _tools()
    for t in tools[1:]:
        t.connected = False
    executor = ToolExecutor(tools, core=["think"])
    assert _names(executor.get_openai_tools(_user("calendar"))) == ["think"]
    assert "tool_search" not in [s.name for s in executor.available_tools()]
    # An account connecting later brings the list back on the next call.
    tools[1].connected = True
    assert _names(executor.get_openai_tools(_user("hello"))) == [
        "think",
        "tool_search",
    ]
    assert "contacts_find" not in _tool_search_description(
        executor.get_openai_tools(_user("hello"))
    )


def test_the_loaded_set_resets_when_the_user_message_changes():
    executor = ToolExecutor(_tools(), core=["think"])
    executor.get_openai_tools(_user("hello"))
    assert _search(executor, names=["get_weather"]).success is True
    same = _names(executor.get_openai_tools(_user("hello")))
    assert "get_weather" in same
    # Same request, later model call in the run: the messages only grow.
    messages = _user("hello") + [Message(role=Role.ASSISTANT, content="hi")]
    assert "get_weather" in _names(executor.get_openai_tools(messages))
    # A new request.
    messages += [Message(role=Role.USER, content="and now something else")]
    assert _names(executor.get_openai_tools(messages)) == ["think", "tool_search"]


def test_a_loaded_tool_still_asks_for_confirmation():
    tools = [_Fake("think"), _Fake("mail_send", confirm=True)]
    asked: list[str] = []

    def deny(prompt: str) -> bool:
        asked.append(prompt)
        return False

    executor = ToolExecutor(
        tools, core=["think"], interactive=True, confirm_callback=deny
    )
    executor.get_openai_tools(_user("hello"))
    assert _search(executor, names=["mail_send"]).success is True
    assert "mail_send" in _names(executor.get_openai_tools(_user("hello")))
    send = ToolCall(id="m1", name="mail_send", arguments="{}")
    result = executor.execute(send)
    assert result.success is False and "denied" in result.content
    assert len(asked) == 1 and "mail_send" in asked[0]
    assert tools[1].calls == 0

    # Without a callback it fails closed, loaded or not.
    bare = ToolExecutor(tools, core=["think"], interactive=True)
    assert "requires confirmation" in bare.execute(send).content
    assert tools[1].calls == 0


def test_a_deferred_tool_called_without_loading_still_goes_through_the_gate():
    tools = [_Fake("think"), _Fake("mail_send", confirm=True)]
    asked: list[str] = []
    executor = ToolExecutor(
        tools,
        core=["think"],
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or True,
    )
    result = executor.execute(ToolCall(id="m1", name="mail_send", arguments="{}"))
    assert result.success is True and tools[1].calls == 1
    assert len(asked) == 1


def test_tool_search_call_runs_through_execute():
    seen: list[str] = []
    bus = MagicMock()
    bus.publish.side_effect = lambda event, data: seen.append(data.get("tool"))
    executor = ToolExecutor(_tools(), bus=bus, core=["think"])
    assert _search(executor, query="weather").success is True
    assert seen.count("tool_search") == 2  # TOOL_CALL_START and TOOL_CALL_END


def test_tool_search_needs_no_capability_but_a_lookalike_is_denied():
    from openjarvis.security.capabilities import CapabilityPolicy

    policy = CapabilityPolicy(default_deny=True)
    executor = ToolExecutor(
        _tools(), core=["think"], capability_policy=policy, agent_id="restricted"
    )
    executor.get_openai_tools(_user("hello"))
    assert _search(executor, query="weather").success is True

    # The reviewed-safe name belongs to the in-tree class alone, whether the
    # impostor claims to be built in or not.
    for module in (_Fake.__module__, "openjarvis.tools.other"):
        impostor = type("Impostor", (_Fake,), {"__module__": module})("tool_search")
        lookalike = ToolExecutor(
            [impostor], capability_policy=policy, agent_id="restricted"
        )
        result = lookalike.execute(ToolCall(id="x", name="tool_search", arguments="{}"))
        assert result.success is False and impostor.calls == 0, module


def test_core_and_preload_parse_from_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[tools]\ncore = ["think", "calculator"]\npreload = 2\n', encoding="utf-8"
    )
    load_config.cache_clear()
    try:
        config = load_config(path)
        defaults = load_config(tmp_path / "missing.toml")
    finally:
        load_config.cache_clear()
    assert config.tools.core == "think,calculator"
    assert config.tools.preload == 2
    assert defaults.tools.core == "" and defaults.tools.preload == 4


def test_the_orchestrator_reads_core_from_config_and_passes_its_messages(monkeypatch):
    cfg = load_config()
    cfg.tools.core = "think"
    cfg.tools.preload = 4
    monkeypatch.setattr("openjarvis.agents._stubs.load_config", lambda: cfg)
    offered: list[list[str]] = []

    def generate(messages, **kw):
        offered.append(_names(kw.get("tools", [])))
        return {
            "content": "done",
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "model": "test-model",
        }

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.generate.side_effect = generate
    agent = OrchestratorAgent(engine, "test-model", tools=_tools())
    agent.run("what's on my calendar today")
    assert offered, "the engine was never called"
    assert offered[0][0] == "think"
    assert "calendar_get_events_today" in offered[0]
    assert "get_weather" not in offered[0]
    assert offered[0][-1] == "tool_search"
