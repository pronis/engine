"""One cockpit talk: a vault read the owner approved covers the rest of the talk, and a
talk that read the vault is secret, so research leaving the box waits for the owner.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import ToolResult
from openjarvis.security import talk_scope
from openjarvis.security.approval_gate import ApprovalGate
from openjarvis.security.approval_policy import ALWAYS_ASK
from openjarvis.security.taint import TaintLabel
from openjarvis.server import chat_taint
from openjarvis.server.models import ChatCompletionRequest, ChatMessage
from openjarvis.server.routes import _handle_agent
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    ApprovalStore,
)


@pytest.fixture(autouse=True)
def _no_talk(monkeypatch, tmp_path):
    monkeypatch.setattr(chat_taint, "_path", lambda: tmp_path / "talk_taint.db")
    talk_scope.begin("")
    talk_scope._grants.clear()
    chat_taint._taints.clear()
    chat_taint._unsaved.clear()
    yield
    talk_scope.begin("")
    talk_scope._grants.clear()


def _read(path: str = "Journal/x.md") -> str:
    return f"Allow execution of tool 'vault_read' with args {{'path': '{path}'}}?"


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


def _gate(store: ApprovalStore, timeout: float = 5.0) -> ApprovalGate:
    return ApprovalGate(
        store=store, timeout=timeout, poll_interval=0.01, only=ALWAYS_ASK
    )


def _answer(store: ApprovalStore, status: str) -> threading.Thread:
    def run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _approve_once(store: ApprovalStore, prompt: str) -> bool:
    answering = _answer(store, STATUS_APPROVED)
    ok = _gate(store).confirm(prompt)
    answering.join()
    return ok


def test_an_approved_read_covers_the_rest_of_its_talk(store) -> None:
    talk_scope.begin("talk-a")
    assert _approve_once(store, _read())
    # Nobody answers now: the second read is let through with no card.
    assert _gate(store, timeout=0.2).confirm(_read("Work/y.md")) is True
    assert store.list_pending() == []


def test_the_row_names_its_talk(store) -> None:
    talk_scope.begin("talk-a")
    seen: list[dict] = []

    def run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                seen.append(dict(pending[0].payload))
                store.update_status(pending[0].id, STATUS_DENIED)
                return
            time.sleep(0.01)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    _gate(store).confirm(_read())
    t.join()
    assert seen and seen[0]["talk"] == "talk-a"


@pytest.mark.parametrize("second_talk", ["talk-b", ""])
def test_another_talk_or_no_talk_asks_again(store, second_talk) -> None:
    talk_scope.begin("talk-a")
    assert _approve_once(store, _read())
    talk_scope.begin(second_talk)
    assert _gate(store, timeout=0.2).confirm(_read()) is False


def test_no_talk_never_grants(store) -> None:
    assert _approve_once(store, _read())
    assert _gate(store, timeout=0.2).confirm(_read()) is False


def test_a_denied_read_grants_nothing(store) -> None:
    talk_scope.begin("talk-a")
    answering = _answer(store, STATUS_DENIED)
    assert _gate(store).confirm(_read()) is False
    answering.join()
    assert _gate(store, timeout=0.2).confirm(_read()) is False


def test_a_taint_ask_never_rides_the_grant(store) -> None:
    talk_scope.begin("talk-a")
    assert _approve_once(store, _read())
    tainted = _read().removesuffix("?") + "? [taint: secret]"
    assert _gate(store, timeout=0.2).confirm(tainted) is False


def test_only_vault_read_is_grantable(store) -> None:
    talk_scope.begin("talk-a")
    private = "Allow execution of tool 'research_private' with args {'question': 'q'}?"
    assert _approve_once(store, private)
    assert _gate(store, timeout=0.2).confirm(private) is False


# -- the talk's taint ------------------------------------------------------


class _Note(BaseTool):
    """Stands in for vault_read: local, and its output is secret whatever it says."""

    tool_id = "vault_read"
    output_taint = frozenset({TaintLabel.SECRET})

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="vault_read", description="note", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="vault_read", content="Went running, felt good.")


class _Research(BaseTool):
    """Stands in for research's `research`, whose question goes to the web."""

    tool_id = "research"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="research", description="web", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name="research", content="started")


class _Engine:
    engine_id = "stub"

    def __init__(self) -> None:
        self.script: list[str] = []

    def generate(self, messages, **kwargs) -> dict:
        done = [m for m in messages if m.role.value == "assistant" and m.tool_calls]
        if len(done) < len(self.script):
            name = self.script[len(done)]
            return {
                "content": "",
                "usage": {},
                "model": "m",
                "finish_reason": "tool_calls",
                "tool_calls": [
                    {"id": f"c{len(done)}", "name": name, "arguments": "{}"}
                ],
            }
        return {"content": "done", "usage": {}, "model": "m", "finish_reason": "stop"}


@pytest.fixture
def rig(monkeypatch):
    cfg = JarvisConfig()
    cfg.security.taint_tracking = True
    monkeypatch.setattr("openjarvis.agents._stubs.load_config", lambda: cfg)
    research, engine = _Research(), _Engine()
    agent = OrchestratorAgent(engine, "m", tools=[_Note(), research], max_turns=4)
    return SimpleNamespace(agent=agent, research=research, engine=engine)


def _chat(rig, texts: list[str], tools: list[str]) -> None:
    rig.engine.script = tools
    roles = ["user" if i % 2 == 0 else "assistant" for i in range(len(texts))]
    req = ChatCompletionRequest(
        model="m",
        messages=[ChatMessage(role=r, content=c) for r, c in zip(roles, texts)],
    )
    _handle_agent(rig.agent, "m", req)


def test_a_note_read_holds_research_in_the_same_turn(rig) -> None:
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?"], ["vault_read", "research"])
    assert TaintLabel.SECRET in rig.agent._executor.taint.labels
    assert rig.research.calls == []


def test_the_talk_stays_secret_on_its_next_turn_and_no_other(rig) -> None:
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?"], ["vault_read"])
    _chat(rig, ["what did I write?", "done", "look it up online"], ["research"])
    assert rig.research.calls == []
    talk_scope.begin("talk-b")
    _chat(rig, ["what did I write?", "done", "look it up online"], ["research"])
    assert rig.research.calls == [{}]


def test_a_talk_the_cockpit_marked_secret_starts_secret(rig) -> None:
    # The cockpit's saved mark holds for a talk this engine has no record of.
    talk_scope.begin("talk-a", secret=True)
    _chat(rig, ["look it up online"], ["research"])
    assert rig.research.calls == []


def test_a_restart_brings_back_every_label_and_only_those(rig) -> None:
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?"], ["vault_read"])
    read = rig.agent._executor.taint
    chat_taint._taints.clear()  # what a restart does
    talk_scope.begin("talk-a", secret=True)
    _chat(rig, ["what did I write?", "done", "and then?"], [])
    assert rig.agent._executor.taint == read
    assert TaintLabel.SECRET in read.labels and TaintLabel.CHAT not in read.labels


def test_a_marked_talk_with_no_record_may_have_read_chats_too(rig) -> None:
    # A talk from before the record existed: the mark says it read something private,
    # not what, so it counts as holding other people's messages as well.
    talk_scope.begin("talk-old", secret=True)
    _chat(rig, ["what did we say?", "done", "add it to my calendar"], [])
    assert rig.agent._executor.taint.labels >= {TaintLabel.SECRET, TaintLabel.CHAT}


def test_a_failed_save_is_tried_again_and_never_dropped(rig, monkeypatch, tmp_path):
    monkeypatch.setattr(chat_taint, "_MAX_CONVERSATIONS", 1)
    good = chat_taint._path()
    talk_scope.begin("talk-a")
    (tmp_path / "file").touch()
    monkeypatch.setattr(chat_taint, "_path", lambda: tmp_path / "file" / "x.db")
    _chat(rig, ["what did I write?"], ["vault_read"])
    talk_scope.begin("talk-b")
    _chat(rig, ["hello"], [])
    assert "talk:talk-a" in chat_taint._taints  # held until it is saved
    monkeypatch.setattr(chat_taint, "_path", lambda: good)
    _chat(rig, ["hello", "done", "again"], [])
    assert chat_taint._unsaved == set()
    chat_taint._taints.clear()
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?", "done", "look it up"], ["research"])
    assert rig.research.calls == []


def test_a_talk_pushed_out_of_memory_is_still_known(rig, monkeypatch) -> None:
    monkeypatch.setattr(chat_taint, "_MAX_CONVERSATIONS", 1)
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?"], ["vault_read"])
    talk_scope.begin("talk-b")
    _chat(rig, ["hello"], [])
    assert "talk:talk-a" not in chat_taint._taints
    talk_scope.begin("talk-a")
    _chat(rig, ["what did I write?", "done", "look it up"], ["research"])
    assert rig.research.calls == []


def test_research_runs_in_a_talk_that_read_nothing(rig) -> None:
    talk_scope.begin("talk-a")
    _chat(rig, ["look it up online"], ["research"])
    assert rig.research.calls == [{}]
