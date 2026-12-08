"""A managed agent's turn (the path `@jarvis` and room bots take) knows today and
reads search results with each date's distance from today already computed.

Talk 2026-11-29: asked whether FOSDEM 2027 still took talks, the local model read
"16 November 2026 FOSDEM 2027: deadline for main track talk proposals" from a real
search and answered "that's tomorrow", 13 days after it had passed. The date was in
its system prompt; the arithmetic was left to the model.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.core.registry import ToolRegistry  # noqa: E402
from openjarvis.core.types import Role  # noqa: E402
from openjarvis.prompt import time_context  # noqa: E402
from openjarvis.server import agent_manager_routes as routes  # noqa: E402
from openjarvis.tools.web_search import WebSearchTool  # noqa: E402

from .test_managed_agent_resolved_tools import _ToolCallingEngine  # noqa: E402

# Two of the results SearXNG returned to that turn, as it returned them.
RESULTS = [
    {
        "title": "Key Dates - FOSDEM 2027",
        "url": "https://fosdem.org/2027/calendar/",
        "content": "16 November 2026 FOSDEM 2027: deadline for main track talk "
        "proposals FOSDEM 2027 Call for Main Track talks 7 December 2026 FOSDEM "
        "Junior 2027: deadline for submitting your proposal",
    },
    {
        "title": "FOSDEM 2027",
        "url": "https://fosdem.org/",
        "content": "Latest news · FOSDEM 2027 Accepted Stands: complete list "
        "15 November 2026 · FOSDEM Junior Call for Participation 8 November 2026",
    },
]
NOW = datetime(2026, 11, 29, 21, 14, tzinfo=ZoneInfo("Europe/Brussels"))


class _SearXNG(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = json.dumps({"results": RESULTS}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def searxng(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _SearXNG)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENJARVIS_WEB_SEARCH_ENGINE", "searxng")
    monkeypatch.setenv("OPENJARVIS_SEARXNG_URL", f"http://127.0.0.1:{server.server_port}")
    yield
    server.shutdown()
    server.server_close()


class _Recording(_ToolCallingEngine):
    async def stream_full(self, messages, *, model, **kwargs):
        self.system = next(m.content for m in messages if m.role is Role.SYSTEM)
        self.user = [m.content for m in messages if m.role is Role.USER][-1]
        async for chunk in super().stream_full(messages, model=model, **kwargs):
            yield chunk


@pytest.mark.asyncio
async def test_a_jarvis_turn_knows_today_and_how_far_each_found_date_is(
    monkeypatch, searxng
):
    monkeypatch.setattr(time_context, "local_now", lambda configured="": NOW)
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda: JarvisConfig())
    ToolRegistry.register_value("web_search", WebSearchTool)
    monkeypatch.setattr(routes, "_confirm_callback_for", lambda *a, **k: None)
    manager = MagicMock()
    manager.list_messages.return_value = []
    engine = _Recording("web_search", {"query": "FOSDEM 2027 CFP deadline"})
    app_state = SimpleNamespace(
        config=JarvisConfig(), memory_backend=None, channel_backend=None,
        channel_bridge=None, _mcp_clients=[], _mcp_tools_cache=([], {}),
    )
    response = await routes._stream_managed_agent(
        manager=manager,
        agent_record={
            "id": "agent-jarvis", "name": "jarvis-abc", "agent_type": "simple",
            "config": {"model": "m", "max_turns": 3, "mcp_tools": False,
                       "tools": ["web_search"], "system_prompt": "You are Jarvis."},
        },
        user_content="look into if I could present at fosdem", message_id="m1",
        engine=engine, bus=None, app_state=app_state,
    )
    async for _ in response.body_iterator:
        pass

    assert engine.system.startswith("You are Jarvis.")
    assert "Today is Sunday 2026-11-29" in engine.system
    assert "21:14" not in engine.system  # the minute rides the user's message
    assert engine.user.endswith("\n\n[Sent at 21:14, the user's local time.]")
    seen = engine.observed_tool_result
    assert "Key Dates - FOSDEM 2027" in seen
    assert "16 November 2026 [13 days ago] FOSDEM 2027: deadline" in seen
    assert "7 December 2026 [in 8 days]" in seen
    assert "15 November 2026 [14 days ago]" in seen
