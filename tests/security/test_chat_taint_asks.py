"""The chat route's confirm callback asks for the executor's taint asks.

Built the way ``cli/serve.py`` builds it (``chat_confirm_kwargs`` on a config
carrying the staff app's ``[security]`` keys) and driven through the real
``ToolExecutor``: an EXTERNAL-gate ask and a SINK_POLICY ask park a card and
wait; any other ``requires_confirmation`` tool is still refused with no card.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from openjarvis.core.config import JarvisConfig, SecurityConfig
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security import approval_gate, taint
from openjarvis.security.taint import TaintLabel, TaintSet
from openjarvis.system.builder import chat_confirm_kwargs
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    ApprovalStore,
)

EXTERNAL = TaintSet.from_labels(TaintLabel.EXTERNAL)


class _Tool(BaseTool):
    tool_id = "t"

    def __init__(self, name: str, gated: bool = False) -> None:
        self._name = name
        self._gated = gated
        self.calls: list[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description="t",
            parameters={},
            requires_confirmation=self._gated,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name=self._name, content="ran")


def _call(name: str) -> ToolCall:
    return ToolCall(id="1", name=name, arguments=json.dumps({"text": "hi"}))


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    monkeypatch.setattr(approval_gate, "_default_store", lambda: s)
    yield s
    s.close()


def _chat(timeout: float = 5.0, tools=None) -> ToolExecutor:
    # The staff app's keys, plus a short wait so a timeout test stays quick.
    config = JarvisConfig(
        security=SecurityConfig(
            taint_tracking=True,
            sink_policy_asks=True,
            approval_timeout_seconds=timeout,
        )
    )
    kwargs = chat_confirm_kwargs(config, None)
    assert kwargs["interactive"] is True
    kwargs["confirm_callback"].__self__._poll = 0.02
    executor = ToolExecutor(
        tools or [_Tool("file_write"), _Tool("shell_exec", gated=True)],
        taint_tracking=True,
        **kwargs,
    )
    executor.reset_taint(EXTERNAL)
    return executor


def _answer(store: ApprovalStore, status: str) -> list:
    """Play the app's card: resolve the first pending row, remember what it held."""
    seen: list = []

    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                seen.append(pending[0])
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    threading.Thread(target=_run, daemon=True).start()
    return seen


def test_an_external_ask_parks_a_card_and_runs_on_approve(store) -> None:
    seen = _answer(store, STATUS_APPROVED)
    executor = _chat()
    result = executor.execute(_call("file_write"))
    assert result.success is True
    assert executor._tools["file_write"].calls == [{"text": "hi"}]
    assert len(seen) == 1
    assert seen[0].payload["tool"] == "file_write"
    assert "Allow execution of tool 'file_write'" in seen[0].description
    # D.14: a taint ask can never be covered by an "always approve" on the tool.
    assert seen[0].permission_key.endswith("#taint")


def test_a_deny_refuses_the_call(store) -> None:
    seen = _answer(store, STATUS_DENIED)
    executor = _chat()
    result = executor.execute(_call("file_write"))
    assert result.success is False
    assert executor._tools["file_write"].calls == []
    assert len(seen) == 1


def test_no_answer_refuses_the_call_after_the_timeout(store) -> None:
    executor = _chat(timeout=0.2)
    result = executor.execute(_call("file_write"))
    assert result.success is False
    assert executor._tools["file_write"].calls == []
    # A card was parked and then expired, not refused before it was shown.
    rows = store._conn.execute("SELECT id FROM pending_actions").fetchall()
    assert len(rows) == 1
    assert store.list_pending() == []


def test_a_sink_policy_ask_reaches_a_card(store, monkeypatch) -> None:
    seen = _answer(store, STATUS_APPROVED)
    monkeypatch.setattr(taint, "_sink_policy_asks", True)
    executor = _chat(tools=[_Tool("web_search")])
    executor.reset_taint(TaintSet.from_labels(TaintLabel.PII))
    result = executor.execute(_call("web_search"))
    assert result.success is True
    assert len(seen) == 1
    assert "[taint: pii]" in seen[0].description


def test_another_gated_tool_is_still_refused_with_no_card(store) -> None:
    executor = _chat(timeout=0.2)
    executor.reset_taint(TaintSet())
    result = executor.execute(_call("shell_exec"))
    assert result.success is False
    assert "no confirmation callback is available" in result.content
    assert store.list_pending() == []
    assert store._conn.execute("SELECT id FROM pending_actions").fetchall() == []


def test_a_remembered_always_approve_does_not_answer_a_taint_ask(store) -> None:
    from openjarvis.tools.approval_store import DECISION_ALWAYS_APPROVE

    store.set_permission(
        "tool_call:file_write", DECISION_ALWAYS_APPROVE, approved=True
    )
    store.set_permission(
        "tool_call:file_write#taint", DECISION_ALWAYS_APPROVE, approved=True
    )
    # Even a stored taint rule: the chat always puts it to the human.
    executor = _chat(timeout=0.2)
    assert executor.execute(_call("file_write")).success is False


def test_research_private_still_asks(store) -> None:
    seen = _answer(store, STATUS_APPROVED)
    executor = _chat(tools=[_Tool("research_private", gated=True)])
    executor.reset_taint(TaintSet())
    assert executor.execute(_call("research_private")).success is True
    assert [a.payload["tool"] for a in seen] == ["research_private"]


def test_the_apps_own_approve_call_is_accepted_without_a_principal(store) -> None:
    """The staff engine runs without auth: no principal, no approver list. A
    taint ask is not an always-ask tool, so the route needs neither."""
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import openjarvis.server.approval_routes as ar

    original = ar._store
    ar._store = store
    try:
        app = fastapi.FastAPI()
        app.include_router(ar.router)
        client = TestClient(app)
        executor = _chat()
        holder: dict = {}

        def _run() -> None:
            holder["result"] = executor.execute(_call("file_write"))

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        pending: list = []
        while time.monotonic() < deadline and not pending:
            pending = client.get("/v1/approvals/pending").json()["actions"]
            time.sleep(0.01)
        assert len(pending) == 1
        approve = client.post(f"/v1/approvals/{pending[0]['id']}/approve")
        assert approve.status_code == 200
        thread.join(5)
        assert holder["result"].success is True
    finally:
        ar._store = original
