"""Deep Research in the app on its own: no door, the person's own model source.

`research.plugin` registers a `research` tool in ``ToolRegistry``; serve adds it
to the tools the route looks in, and each step the run prints reaches the chat as a
``step`` event, as it does through a friend's door."""

from __future__ import annotations

import json
import sys
import textwrap

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.cli.serve import _with_local_research_tool
from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.server import research_router
from openjarvis.tools._stubs import BaseTool, ToolSpec

STEPS = ["Searching the web: boiling point", "Reading https://a.example/boil"]

# Stands in for `python -m research.cli ask ...`: steps on stderr, JSON on stdout.
FAKE_CLI = textwrap.dedent(
    f"""
    import json, os, sys
    assert os.environ.get("PRONIS_RESEARCH_PROGRESS") == "1"
    assert os.environ["PRONIS_RESEARCH_API_KEY"] == "sk-test-not-a-real-key"
    assert os.environ["PRONIS_RESEARCH_MODEL"] == "local-model"
    for step in {STEPS!r}:
        print("progress: " + step, file=sys.stderr, flush=True)
    print(json.dumps({{"digest": "Water boils near 85 C on Mont Blanc.",
                      "claims": [], "sources": ["https://a.example/boil"]}}))
    """
)


def _events(response) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def test_each_step_of_a_standalone_run_reaches_the_stream(monkeypatch, tmp_path):
    pytest.importorskip("research.plugin")
    from research.plugin import ResearchTool

    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE_CLI)
    monkeypatch.setenv("PRONIS_RESEARCH_STANDALONE", "1")
    monkeypatch.setenv("PRONIS_RESEARCH_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("PRONIS_RESEARCH_MODEL", "local-model")
    monkeypatch.setenv("PRONIS_RESEARCH_CLI", f"{sys.executable} {script}")

    cfg = JarvisConfig()
    cfg.deep_research.tool = "research"
    monkeypatch.setattr(research_router, "load_config", lambda: cfg)
    tools = _with_local_research_tool(cfg, [])
    assert [t.spec.name for t in tools] == ["research"]
    assert isinstance(tools[0], ResearchTool)

    app = FastAPI()
    app.include_router(research_router.router)
    app.state.mcp_tools = tools
    research_router._RUNS.clear()
    events = _events(
        TestClient(app).post("/api/research", json={"query": "boiling point"})
    )

    assert [e["text"] for e in events if e["type"] == "step"] == STEPS
    kinds = [e["type"] for e in events]
    assert kinds.index("step") < kinds.index("synthesis")
    assert events[-1]["type"] == "done"
    assert "85 C" in "".join(e["text"] for e in events if e["type"] == "synthesis")
    assert "sk-test-not-a-real-key" not in json.dumps(events)


class _Local(BaseTool):
    tool_id = "standalone_probe"
    spec = ToolSpec(name="standalone_probe", description="d", parameters={})

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content="x", success=True)


def test_the_tool_the_setting_names_joins_the_mcp_tools_only_when_nobody_lends_it():
    if not ToolRegistry.contains("standalone_probe"):
        ToolRegistry.register_value("standalone_probe", _Local)
    cfg = JarvisConfig()
    assert _with_local_research_tool(cfg, []) == []  # no setting, nothing added
    cfg.deep_research.tool = "standalone_probe"
    added = _with_local_research_tool(cfg, [])
    assert [t.spec.name for t in added] == ["standalone_probe"]
    # A door's MCP tool of that name wins: the list is returned as it came.
    lent = [_Local()]
    assert _with_local_research_tool(cfg, lent) is lent
    # A name nothing registers (research missing from the bundle) adds nothing.
    cfg.deep_research.tool = "no_such_tool"
    assert _with_local_research_tool(cfg, []) == []


def _app_with(monkeypatch, cfg, tools):
    monkeypatch.setattr(research_router, "load_config", lambda: cfg)
    app = FastAPI()
    app.include_router(research_router.router)
    app.state.mcp_tools = tools
    return TestClient(app)


def _local_agent_stub(monkeypatch):
    async def stub(query, **kwargs):
        yield 'data: {"type": "synthesis", "text": "from the local agent"}\n\n'
        yield 'data: {"type": "done", "usage": {}}\n\n'

    monkeypatch.setattr(research_router, "_stream_research", stub)


def test_standalone_with_research_missing_falls_back_to_the_local_agent(monkeypatch):
    cfg = JarvisConfig()
    cfg.deep_research.tool = "research"
    monkeypatch.setenv("PRONIS_RESEARCH_STANDALONE", "1")
    monkeypatch.setattr(research_router, "_missing_warned", False)
    _local_agent_stub(monkeypatch)
    client = _app_with(monkeypatch, cfg, [])
    for _ in range(2):
        events = _events(client.post("/api/research", json={"query": "q"}))
        assert [e["type"] for e in events] == ["synthesis", "done"]


def test_a_door_whose_tool_is_gone_still_says_so(monkeypatch):
    cfg = JarvisConfig()
    cfg.deep_research.tool = "research"
    monkeypatch.delenv("PRONIS_RESEARCH_STANDALONE", raising=False)
    _local_agent_stub(monkeypatch)
    app = _app_with(monkeypatch, cfg, [])
    events = _events(app.post("/api/research", json={"query": "q"}))
    assert events[0]["type"] == "error"


def test_an_mcp_edit_in_settings_keeps_the_local_research_tool(monkeypatch):
    from openjarvis.server import mcp_servers_router

    cfg = JarvisConfig()
    cfg.deep_research.tool = "standalone_probe"
    if not ToolRegistry.contains("standalone_probe"):
        ToolRegistry.register_value("standalone_probe", _Local)
    monkeypatch.setattr(
        "openjarvis.mcp.loader.load_mcp_tools_from_config", lambda *a, **k: ([], [])
    )
    app = FastAPI()
    app.state.mcp_tools = [_Local()]
    mcp_servers_router.reload_mcp_tools(app, cfg)
    assert [t.spec.name for t in app.state.mcp_tools] == ["standalone_probe"]


def test_the_app_on_its_own_lends_only_research(monkeypatch):
    from openjarvis.cli.serve import _UNLENT_RESEARCH_TOOLS, _drop_unlent_research_tools

    names = ("research", *_UNLENT_RESEARCH_TOOLS)
    added = [n for n in names if not ToolRegistry.contains(n)]
    for name in added:
        ToolRegistry.register_value(name, _Local)
    monkeypatch.setenv("PRONIS_RESEARCH_STANDALONE", "1")
    try:
        _drop_unlent_research_tools()
        assert ToolRegistry.contains("research")
        assert not any(ToolRegistry.contains(n) for n in _UNLENT_RESEARCH_TOOLS)
    finally:
        for name in added:
            ToolRegistry._entries().pop(name, None)
