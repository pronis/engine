"""A caller's taint stamp on a managed-agent message reaches the turn's executor.

hai-texting's @jarvis inlines a room's earlier lines into the prompt and stamps the
message "chat" when any of them is someone else's. The stamp must gate the stream
turn and every later turn of the same talk; an unknown label is refused, never dropped
(security review 2026-11-29).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.manager import AgentManager  # noqa: E402
from openjarvis.security.taint import TaintLabel  # noqa: E402
from openjarvis.server.agent_manager_routes import (
    create_agent_manager_router,  # noqa: E402
)
from openjarvis.tools._stubs import ToolExecutor  # noqa: E402


@pytest.fixture
def manager():
    with tempfile.TemporaryDirectory() as tmpdir:
        mgr = AgentManager(db_path=str(Path(tmpdir) / "agents.db"))
        yield mgr
        mgr.close()


@pytest.fixture
def client(manager):
    from openjarvis.engine._stubs import StreamChunk

    engine = MagicMock()
    engine.engine_id = "mock"
    engine._model = "test-model"
    engine.health.return_value = True

    async def _stream_full(messages, *, model, **kwargs):
        yield StreamChunk(content="ok")
        yield StreamChunk(finish_reason="stop")

    engine.stream_full = _stream_full
    app = FastAPI()
    app.state.engine = engine
    app.state.bus = None
    for router in create_agent_manager_router(manager):
        app.include_router(router)
    return TestClient(app)


def _seeded(client, agent_id: str, body: dict) -> list:
    """The labels the stream turn's executor was seeded with."""
    seen: list = []
    real = ToolExecutor.add_taint

    def record(self, taint):
        seen.extend(sorted(label.value for label in taint.labels))
        return real(self, taint)

    with patch.object(ToolExecutor, "add_taint", record):
        res = client.post(f"/v1/managed-agents/{agent_id}/messages",
                          json={"stream": True, "mode": "immediate", **body})
    assert res.status_code == 200, res.text
    return seen


def test_a_stamped_message_is_stored_with_its_label(manager, client) -> None:
    agent = manager.create_agent(name="chat", agent_type="simple")
    res = client.post(f"/v1/managed-agents/{agent['id']}/messages",
                      json={"content": "hi", "mode": "queued", "taint": ["chat"]})
    assert res.status_code == 200
    assert res.json()["taint"] == ["chat"]
    stored = manager.list_messages(agent["id"])
    assert stored and stored[0]["taint"] == ["chat"]


def test_an_unknown_label_is_refused(manager, client) -> None:
    agent = manager.create_agent(name="chat", agent_type="simple")
    res = client.post(f"/v1/managed-agents/{agent['id']}/messages",
                      json={"content": "hi", "stream": True, "taint": ["chta"]})
    assert res.status_code == 422
    assert manager.list_messages(agent["id"]) == []
    # The refusal released the tick: the next turn runs.
    assert _seeded(client, agent["id"], {"content": "again"}) == []


def test_the_stream_turn_is_seeded_with_the_stamp(manager, client) -> None:
    agent = manager.create_agent(name="chat", agent_type="simple")
    seen = _seeded(client, agent["id"], {"content": "hi", "taint": ["chat"]})
    assert TaintLabel.CHAT.value in seen


def test_a_later_turn_of_the_talk_keeps_the_stamp(manager, client) -> None:
    agent = manager.create_agent(name="chat", agent_type="simple")
    _seeded(client, agent["id"], {"content": "hi", "taint": ["chat"]})
    later = _seeded(client, agent["id"], {"content": "and now?"})
    assert TaintLabel.CHAT.value in later


def test_an_unstamped_talk_starts_clean(manager, client) -> None:
    agent = manager.create_agent(name="chat", agent_type="simple")
    assert _seeded(client, agent["id"], {"content": "hi"}) == []
