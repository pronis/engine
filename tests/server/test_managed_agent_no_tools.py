"""A managed agent's turn that runs with no tools is told so in its system prompt.

About a quarter of `@jarvis` turn starts (late hits, cut-off continuations)
reach the model with no tools (scan of 75 answers, 2026-11-30). Nothing said so:
one such turn wrote three web_search calls as text, which went out as the answer
(2026-11-28); another answered "Shutdown sequence initiated." with nothing run.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import Role  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402

from .test_managed_agent_wrap_up import _Probe  # noqa: E402


class _Answers:
    """Answers at once; keeps the messages and tools of each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[list, bool]] = []

    async def stream_full(self, messages, *, model, **kwargs):
        self.calls.append((list(messages), bool(kwargs.get("tools"))))
        yield StreamChunk(content="ok")
        yield StreamChunk(finish_reason="stop")


async def _system(tools: list[str]) -> tuple[str, bool]:
    ToolRegistry.register_value("wrap_up_probe", _Probe)
    manager = MagicMock()
    manager.list_messages.return_value = []
    app_state = SimpleNamespace(
        config=SimpleNamespace(memory_files=None, system_prompt=None),
        memory_backend=None, channel_backend=None, channel_bridge=None,
        _mcp_clients=[], _mcp_tools_cache=([], {}),
    )
    engine = _Answers()
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={"id": "a1", "name": "axela-t", "agent_type": "simple",
                      "config": {"model": "m", "mcp_tools": False, "tools": tools,
                                 "system_prompt": "Someone called you in a chat."}},
        user_content="@axela what do you think about connecting ingram cloud to "
        "zed? Do research online first, then into my notes.",
        message_id="m1", engine=engine, bus=None, app_state=app_state,
    )
    async for _ in response.body_iterator:
        pass
    messages, offered = engine.calls[0]
    system = "\n".join(m.content for m in messages if m.role == Role.SYSTEM)
    return system, offered


@pytest.mark.asyncio
async def test_a_turn_with_no_tools_is_told_it_has_none():
    system, offered = await _system([])
    assert not offered
    assert routes._NO_TOOLS in system


@pytest.mark.asyncio
async def test_a_turn_with_tools_is_not_told_it_has_none():
    system, offered = await _system(["wrap_up_probe"])
    assert offered
    assert routes._NO_TOOLS not in system
    assert system.startswith("Someone called you")
