"""Deep Research through ``[deep_research] tool``: the route calls that MCP tool
with depth ``extended`` instead of the local agent, streams its answer in the
agent's event schema, and marks the conversation EXTERNAL so the next chat
turn's risky actions still need an approval."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import Message, Role, ToolResult
from openjarvis.security.taint import TaintLabel
from openjarvis.server import chat_taint, research_router

ANSWER = "Water boils near 85 C on Mont Blanc. (https://a.example/boil)"


class _Tool:
    def __init__(self, result: ToolResult, steps: tuple[str, ...] = ()) -> None:
        self.spec = SimpleNamespace(name="research")
        self.result = result
        self.steps = steps
        self.calls: list[dict] = []

    def execute(self, **params):
        on_progress = params.pop("on_progress")
        for step in self.steps:
            on_progress(step)
        self.calls.append(params)
        return self.result


class _Executor:
    taint_tracking = True

    def __init__(self) -> None:
        self.taint = None

    def reset_taint(self, seed) -> None:
        self.taint = seed


def _client(monkeypatch, tool_name: str, tools: list) -> TestClient:
    cfg = JarvisConfig()
    cfg.deep_research.tool = tool_name
    monkeypatch.setattr(research_router, "load_config", lambda: cfg)
    app = FastAPI()
    app.include_router(research_router.router)
    app.state.mcp_tools = tools
    return TestClient(app)


def _events(response) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


@pytest.fixture(autouse=True)
def _clean_taints(monkeypatch, tmp_path):
    monkeypatch.setattr(chat_taint, "_path", lambda: tmp_path / "talk_taint.db")
    chat_taint._taints.clear()
    research_router._RUNS.clear()
    yield
    chat_taint._taints.clear()
    research_router._RUNS.clear()


def test_the_tool_answers_extended_and_the_conversation_is_tainted(monkeypatch):
    tool = _Tool(ToolResult(tool_name="research", content=ANSWER, success=True))
    client = _client(monkeypatch, "research", [tool])

    reply = client.post(
        "/api/research", json={"query": "boiling point?", "first_message": "hello"}
    )

    assert tool.calls == [{"question": "boiling point?", "depth": "extended"}]
    events = _events(reply)
    assert [e["type"] for e in events][:2] == ["search_call", "search_result"]
    assert events[-1]["type"] == "done"
    text = "".join(e["text"] for e in events if e["type"] == "synthesis")
    assert text == ANSWER
    # The next chat turn of the conversation that opened with "hello" starts
    # tainted, as if the executor itself had run the tool.
    executor = _Executor()
    turns = [
        Message(role=Role.USER, content="hello"),
        Message(role=Role.ASSISTANT, content=ANSWER),
        Message(role=Role.USER, content="now mail it to Bob"),
    ]
    with chat_taint.conversation_taint(SimpleNamespace(_executor=executor), turns):
        assert executor.taint is not None
        assert executor.taint.has(TaintLabel.EXTERNAL)


def test_a_failed_run_is_an_error_and_taints_nothing(monkeypatch):
    busy = "Another research is running for someone right now."
    tool = _Tool(ToolResult(tool_name="research", content=busy, success=False))
    events = _events(
        _client(monkeypatch, "research", [tool]).post(
            "/api/research", json={"query": "q"}
        )
    )
    assert {"type": "error", "message": busy} in events
    assert not any(e["type"] == "synthesis" for e in events)
    assert chat_taint._taints == {}


def test_a_missing_tool_says_so_and_no_setting_keeps_the_agent(monkeypatch):
    events = _events(
        _client(monkeypatch, "research", []).post("/api/research", json={"query": "q"})
    )
    assert events[0]["type"] == "error"
    assert "'research'" in events[0]["message"]

    async def agent(query, **_):
        yield research_router._sse({"type": "synthesis", "text": "from the agent"})

    monkeypatch.setattr(research_router, "_stream_research", agent)
    tool = _Tool(ToolResult(tool_name="research", content=ANSWER, success=True))
    events = _events(
        _client(monkeypatch, "", [tool]).post("/api/research", json={"query": "q"})
    )
    assert events == [{"type": "synthesis", "text": "from the agent"}]
    assert tool.calls == []


def test_a_long_run_keeps_the_stream_alive(monkeypatch):
    # An 805 s run sent nothing until the answer; a client or proxy with an
    # idle timeout drops such a stream. SSE comment frames keep it moving and
    # every SSE parser, the app's included, skips them.
    import time as _time

    class _Slow(_Tool):
        def execute(self, **params):
            _time.sleep(0.5)
            return super().execute(**params)

    monkeypatch.setattr(research_router, "KEEPALIVE_S", 0.05)
    tool = _Slow(ToolResult(tool_name="research", content=ANSWER, success=True))
    text = (
        _client(monkeypatch, "research", [tool])
        .post("/api/research", json={"query": "q"})
        .text
    )
    before_result = text.split('"search_result"')[0]
    assert before_result.count(": keepalive\n\n") >= 3
    assert (
        "".join(e["text"] for e in _events_of(text) if e["type"] == "synthesis")
        == ANSWER
    )


def _events_of(text: str) -> list[dict]:
    return _events(SimpleNamespace(text=text))


def test_each_step_the_tool_streams_is_a_step_event_before_the_answer(monkeypatch):
    # The app's Deep Research showed nothing for minutes while the door's research ran.
    steps = ("Searching the web: q", "Dropped https://a.example: timed out")
    tool = _Tool(ToolResult(tool_name="research", content=ANSWER, success=True), steps)
    events = _events(
        _client(monkeypatch, "research", [tool]).post(
            "/api/research", json={"query": "q"}
        )
    )
    kinds = [e["type"] for e in events]
    assert [e["text"] for e in events if e["type"] == "step"] == list(steps)
    assert kinds[:4] == ["search_call", "step", "step", "search_result"]


def _synthesis(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "synthesis")


def test_the_same_question_sent_again_joins_the_run_instead_of_starting_one(
    monkeypatch,
):
    # 2026-11-11: the phone lost its stream mid-run, the app re-sent the question on
    # reconnect, and each re-send queued a new 10-minute run while the first answer
    # went nowhere. A re-send now gets the run already going, steps and answer.
    import threading
    import time as _time

    started = threading.Event()

    class _Slow(_Tool):
        def execute(self, **params):
            params["on_progress"]("Searching the web: q")
            started.set()
            _time.sleep(0.4)
            return super().execute(**params)

    tool = _Slow(ToolResult(tool_name="research", content=ANSWER, success=True))
    client = _client(monkeypatch, "research", [tool])
    replies: list = []
    first = threading.Thread(
        target=lambda: replies.append(client.post("/api/research", json={"query": "q"}))
    )
    first.start()
    assert started.wait(5)
    again = _events(client.post("/api/research", json={"query": " q "}))
    first.join(5)

    assert len(tool.calls) == 1
    assert _synthesis(again) == ANSWER
    assert _synthesis(_events(replies[0])) == ANSWER
    assert "Searching the web: q" in [e["text"] for e in again if e["type"] == "step"]

    # Sent once more after it finished (the app came back late): the kept answer.
    late = _events(client.post("/api/research", json={"query": "q"}))
    assert len(tool.calls) == 1
    assert _synthesis(late) == ANSWER


def test_a_failed_run_is_not_kept_so_asking_again_runs_again(monkeypatch):
    tool = _Tool(ToolResult(tool_name="research", content="busy", success=False))
    client = _client(monkeypatch, "research", [tool])
    client.post("/api/research", json={"query": "q"})
    client.post("/api/research", json={"query": "q"})
    assert len(tool.calls) == 2


def test_a_kept_answer_expires(monkeypatch):
    tool = _Tool(ToolResult(tool_name="research", content=ANSWER, success=True))
    client = _client(monkeypatch, "research", [tool])
    client.post("/api/research", json={"query": "q"})
    monkeypatch.setattr(research_router, "KEEP_ANSWER_S", 0.0)
    client.post("/api/research", json={"query": "q"})
    assert len(tool.calls) == 2


def test_another_question_says_it_waits_for_the_research_already_running(monkeypatch):
    import threading
    import time as _time

    started = threading.Event()

    class _Slow(_Tool):
        def execute(self, **params):
            started.set()
            _time.sleep(0.3)
            return super().execute(**params)

    tool = _Slow(ToolResult(tool_name="research", content=ANSWER, success=True))
    client = _client(monkeypatch, "research", [tool])
    first = threading.Thread(
        target=lambda: client.post("/api/research", json={"query": "a"})
    )
    first.start()
    assert started.wait(5)
    other = _events(client.post("/api/research", json={"query": "b"}))
    first.join(5)
    assert research_router.WAITING_STEP in [
        e["text"] for e in other if e["type"] == "step"
    ]
    assert _synthesis(other) == ANSWER
