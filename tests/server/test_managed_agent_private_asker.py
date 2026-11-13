"""A friend's managed agent asks the owner before a secret read, on the real SSE path.

``tests/security/test_private_asker.py`` covers the executor and the gate; this one
proves the route names the asker where the tool thread (``asyncio.to_thread``) reads
it (D.131).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.security import talk_scope  # noqa: E402
from openjarvis.security.taint import TaintLabel  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolSpec  # noqa: E402

from .test_managed_agent_resolved_tools import _ToolCallingEngine  # noqa: E402


class _SecretDay(BaseTool):
    tool_id = "secret_day_probe"
    output_taint = frozenset({TaintLabel.SECRET})
    calls = 0

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="the owner's day",
            parameters={"type": "object", "properties": {}},
        )

    def execute(self, **params) -> ToolResult:
        type(self).calls += 1
        return ToolResult(tool_name=self.tool_id, content="09:00 Standup")


@pytest.fixture(autouse=True)
def _owner():
    yield
    talk_scope.begin_agent({})


async def _run(monkeypatch, config: dict) -> tuple[list[tuple[str, str]], str]:
    _SecretDay.calls = 0
    ToolRegistry.register_value("secret_day_probe", _SecretDay)
    asked: list[tuple[str, str]] = []

    def deny(prompt: str) -> bool:
        asked.append((prompt, talk_scope.asker()))
        return False

    monkeypatch.setattr(routes, "_confirm_callback_for", lambda *a, **k: deny)
    manager = MagicMock()
    manager.list_messages.return_value = []
    engine = _ToolCallingEngine(tool_name="secret_day_probe", arguments={})
    app_state = SimpleNamespace(
        config=SimpleNamespace(memory_files=None, system_prompt=None),
        memory_backend=None, channel_backend=None, channel_bridge=None,
        _mcp_clients=[], _mcp_tools_cache=([], {}),
    )
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={
            "id": "agent-friend", "name": "jarvis-t", "agent_type": "simple",
            "config": {"model": "m", "max_turns": 3, "mcp_tools": False,
                       "tools": ["secret_day_probe"], **config},
        },
        user_content="what is his day?", message_id="m1",
        engine=engine, bus=None, app_state=app_state,
    )
    async for _ in response.body_iterator:
        pass
    return asked, engine.observed_tool_result


@pytest.mark.asyncio
async def test_a_friends_secret_read_is_put_to_the_owner_naming_them(monkeypatch):
    asked, seen = await _run(monkeypatch, {"private": True, "asker": "Ada (whatsapp)"})
    assert [who for _, who in asked] == ["Ada (whatsapp)"]
    assert _SecretDay.calls == 0 and "09:00" not in seen


@pytest.mark.asyncio
async def test_the_owners_own_secret_read_runs_with_no_card(monkeypatch):
    talk_scope.begin_agent({"private": True, "asker": "left over"})
    asked, seen = await _run(monkeypatch, {"private": False})
    assert asked == [] and _SecretDay.calls == 1 and "09:00" in seen
