"""A managed-agent turn writes long-term memory only for a principal the config admits.

The chat route sets ``MEMORY_WRITES`` from ``security.memory_write_principals``;
the managed-agent routes did not, so the ContextVar kept its default (True) and
any authenticated caller's managed turn could call ``remember``.
"""

from __future__ import annotations

import contextvars
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.manager import AgentManager  # noqa: E402
from openjarvis.engine._stubs import StreamChunk  # noqa: E402
from openjarvis.memory.service import MEMORY_WRITES  # noqa: E402
from openjarvis.server.agent_manager_routes import (  # noqa: E402
    _start_managed_worker,
    create_agent_manager_router,
)


@pytest.fixture
def manager():
    with tempfile.TemporaryDirectory() as tmpdir:
        mgr = AgentManager(db_path=str(Path(tmpdir) / "agents.db"))
        yield mgr
        mgr.close()


def _app(manager: AgentManager, seen: list[bool]) -> TestClient:
    engine = MagicMock()
    engine.engine_id = "mock"
    engine._model = "test-model"
    engine.health.return_value = True

    async def _stream_full(messages, *, model, **kwargs):
        seen.append(MEMORY_WRITES.get())
        yield StreamChunk(content="ok")
        yield StreamChunk(finish_reason="stop")

    engine.stream_full = _stream_full
    app = FastAPI()
    app.state.engine = engine
    app.state.bus = None
    app.state.config = SimpleNamespace(
        security=SimpleNamespace(memory_write_principals=["surface"])
    )

    @app.middleware("http")
    async def _principal(request: Request, call_next):
        # Stands in for AuthMiddleware: the header names the caller.
        request.state.principal = request.headers.get("x-test-principal")
        return await call_next(request)

    for router in create_agent_manager_router(manager):
        app.include_router(router)
    return TestClient(app)


def test_streamed_turn_writes_memory_only_for_a_writer(manager):
    seen: list[bool] = []
    client = _app(manager, seen)
    agent = manager.create_agent(name="gate", agent_type="simple")
    url = f"/v1/managed-agents/{agent['id']}/messages"
    for who in ("jarvis", "surface"):
        resp = client.post(url, json={"content": "hi", "stream": True},
                           headers={"x-test-principal": who})
        assert resp.status_code == 200
    assert seen == [False, True]


def test_worker_thread_carries_the_request_context():
    app_state = SimpleNamespace()
    got: list[bool] = []
    done = threading.Event()
    ctx = contextvars.copy_context()

    def target() -> None:
        got.append(MEMORY_WRITES.get())
        done.set()

    def start() -> None:
        MEMORY_WRITES.set(False)
        _start_managed_worker(app_state, target, name="gate-test")

    ctx.run(start)
    assert done.wait(5)
    assert got == [False]
