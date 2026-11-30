"""A @jarvis turn holding someone else's chat line asks the owner before a web search.

The whole path in one turn, through the managed-agent stream route that hai-texting
calls: a message stamped "chat" (or a `chat_messages` read) leaves the lane CHAT, the
model then calls `web_search`, the executor puts it to the owner's confirm callback
(the approval card), and a denied card means the search never runs. The pieces have
their own tests (test_message_taint_stamp, test_chat_label, test_chat_taint_asks); this
one holds the seams between them (D.171, D.173).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.security import taint as taint_mod  # noqa: E402
from openjarvis.security.taint import TAINT_KEY, TaintLabel  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolSpec  # noqa: E402

RAN: list[str] = []


def _probe(name: str, taint: frozenset = frozenset()) -> type[BaseTool]:
    class Probe(BaseTool):
        tool_id = name
        output_taint = taint

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name=name, description=name,
                            parameters={"type": "object", "properties": {}})

        def execute(self, **params) -> ToolResult:
            RAN.append(name)
            return ToolResult(tool_name=name, content=f"{name} output")

    return Probe


class _Calls:
    """Calls each named tool in turn while tools are offered, then answers."""

    def __init__(self, *names: str) -> None:
        self.names = list(names)

    async def stream_full(self, messages, *, model, **kwargs):
        if kwargs.get("tools") and self.names:
            name = self.names.pop(0)
            yield StreamChunk(tool_calls=[{
                "index": 0, "id": f"call-{name}", "type": "function",
                "function": {"name": name, "arguments": "{}"}}],
                finish_reason="tool_calls")
            return
        yield StreamChunk(content="done")
        yield StreamChunk(finish_reason="stop")


@pytest.fixture
def rig(monkeypatch):
    RAN.clear()
    entries = ToolRegistry._entries()
    monkeypatch.setitem(entries, "web_search", _probe("web_search"))
    monkeypatch.setitem(entries, "chat_messages",
                        _probe("chat_messages", frozenset({TaintLabel.CHAT})))
    monkeypatch.setattr(taint_mod, "_sink_policy_asks", True)
    asked: list[str] = []
    answer = {"approve": False}

    def card(prompt: str) -> bool:
        asked.append(prompt)
        return answer["approve"]

    monkeypatch.setattr(routes, "_confirm_callback_for", lambda config, bus: card)
    return SimpleNamespace(asked=asked, answer=answer)


async def _turn(engine, stamp: list[str], config: dict | None = None) -> None:
    manager = MagicMock()
    stored = [{"id": "m1", TAINT_KEY: stamp}] if stamp else []
    manager.list_messages.return_value = stored
    app_state = SimpleNamespace(
        config=SimpleNamespace(memory_files=None, system_prompt=None),
        memory_backend=None, channel_backend=None, channel_bridge=None,
        _mcp_clients=[], _mcp_tools_cache=([], {}))
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={"id": "a1", "name": "jarvis-t", "agent_type": "simple",
                      "config": {"model": "m", "mcp_tools": False, "max_turns": 4,
                                 "tools": ["chat_messages", "web_search"],
                                 **(config or {})}},
        user_content="is that true? look it up online", message_id="m1",
        engine=engine, bus=None, app_state=app_state)
    async for frame in response.body_iterator:
        json.dumps(str(frame))  # drain the stream so every turn runs


def _web_asks(rig) -> list[str]:
    return [p for p in rig.asked if "'web_search'" in p and "chat" in p]


@pytest.mark.asyncio
async def test_a_chat_stamped_turn_asks_before_web_search_and_a_deny_stops_it(rig):
    await _turn(_Calls("web_search"), ["chat"])
    assert len(_web_asks(rig)) == 1
    assert RAN == []


@pytest.mark.asyncio
async def test_an_approved_card_lets_the_search_run(rig):
    rig.answer["approve"] = True
    await _turn(_Calls("web_search"), ["chat"])
    assert len(_web_asks(rig)) == 1 and RAN == ["web_search"]


@pytest.mark.asyncio
async def test_reading_the_chat_with_the_tool_gates_the_search_after_it(rig):
    await _turn(_Calls("chat_messages", "web_search"), [])
    assert RAN == ["chat_messages"] and len(_web_asks(rig)) == 1


@pytest.mark.asyncio
async def test_a_trusted_callers_chat_turn_reaches_the_owners_card_too(rig):
    await _turn(_Calls("web_search"), ["chat"], {"private": True, "asker": "Anton"})
    assert len(_web_asks(rig)) == 1 and RAN == []


@pytest.mark.asyncio
async def test_an_unstamped_turn_searches_with_no_card(rig):
    await _turn(_Calls("web_search"), [])
    assert rig.asked == [] and RAN == ["web_search"]
