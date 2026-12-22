"""DuckDuckGo says "No results found." at random for a query that works seconds later.

With no SearXNG (the desktop app on its own, a fresh install) it is the only search
engine left, so one such answer must not fail the model's search: it is tried again."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

from openjarvis.tools.web_search import WebSearchTool

ROW = {"title": "T", "href": "https://s.test/", "body": "B"}


@pytest.fixture
def ddgs(monkeypatch):
    for name in ("OPENJARVIS_SEARXNG_URL", "TAVILY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENJARVIS_WEB_SEARCH_ENGINE", "duckduckgo")
    client = MagicMock()
    module = MagicMock()
    module.DDGS.return_value = client
    monkeypatch.setitem(sys.modules, "ddgs", module)
    return client


def _tool(waits):
    tool = WebSearchTool()
    tool._sleep = waits.append
    return tool


def test_a_passing_no_results_is_tried_again(ddgs):
    flake = RuntimeError("No results found.")
    ddgs.text.side_effect = [flake, flake, [ROW]]
    waits: list[float] = []
    result = _tool(waits).execute(query="brussels good move")
    assert result.success, result.content
    assert "https://s.test/" in result.content
    assert ddgs.text.call_count == 3
    assert waits == [2, 4]


def test_a_failure_that_stays_is_reported_after_the_last_try(ddgs):
    ddgs.text.side_effect = RuntimeError("No results found.")
    waits: list[float] = []
    result = _tool(waits).execute(query="q")
    assert not result.success
    assert "No results found." in result.content
    assert ddgs.text.call_count == 3


def test_the_number_of_tries_is_a_setting(ddgs, monkeypatch):
    from openjarvis.core.config import WebSearchToolConfig

    assert WebSearchToolConfig().search_tries == 3
    cfg = MagicMock()
    cfg.tools.web_search = WebSearchToolConfig(search_tries=1)
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda: cfg)
    ddgs.text.side_effect = RuntimeError("No results found.")
    result = _tool([]).execute(query="q")
    assert not result.success and ddgs.text.call_count == 1
