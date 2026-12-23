"""The searxng engine of web_search, against an in-process fake SearXNG."""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest

from openjarvis.tools.web_search import SEARXNG_URL_ENV, WebSearchTool

RESULTS = [
    {"title": "Result A", "url": "https://a.test/", "content": "Text A", "engine": "x"},
    {"title": "Result B", "url": "https://b.test/", "content": "Text B"},
    {"title": "Result C", "url": "https://c.test/", "content": "Text C"},
]


class _Fake(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        server = self.server
        server.seen.append(self.path)
        if server.delay:
            time.sleep(server.delay)
        body = json.dumps(server.payload).encode()
        self.send_response(server.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def searxng():
    server = HTTPServer(("127.0.0.1", 0), _Fake)
    server.seen, server.payload, server.status, server.delay = (
        [],
        {"results": RESULTS},
        200,
        0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        SEARXNG_URL_ENV,
        "OPENJARVIS_WEB_SEARCH_ENGINE",
        "TAVILY_API_KEY",
        "YOUDOTCOM_API_KEY",
        "SERPLY_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def _ddgs_stub(monkeypatch, rows=()):
    ddgs = MagicMock()
    ddgs.text.return_value = list(rows)
    module = MagicMock()
    module.DDGS.return_value = ddgs
    monkeypatch.setitem(sys.modules, "ddgs", module)


def test_results_are_parsed_in_the_shared_format(searxng):
    result = WebSearchTool(engine="searxng", searxng_url=searxng.url).execute(
        query="x y"
    )
    assert result.success is True
    assert result.content.startswith(
        "### Result A\nSource: https://a.test/\nSummary: Text A"
    )
    assert "\n\n---\n\n### Result B" in result.content
    assert result.metadata == {"num_results": 3, "engine": "searxng"}


def test_only_q_and_format_are_sent(searxng):
    WebSearchTool(engine="searxng", searxng_url=searxng.url + "/").execute(
        query="a&b=c d"
    )
    parsed = urlparse(searxng.seen[0])
    assert parsed.path == "/search"
    assert parse_qs(parsed.query) == {"q": ["a&b=c d"], "format": ["json"]}


def test_max_results_cuts_the_list(searxng):
    result = WebSearchTool(engine="searxng", searxng_url=searxng.url).execute(
        query="q", max_results=2
    )
    assert result.metadata["num_results"] == 2
    assert "Result C" not in result.content


def test_empty_results(searxng):
    searxng.payload = {"results": []}
    result = WebSearchTool(engine="searxng", searxng_url=searxng.url).execute(query="q")
    assert result.success is True
    assert result.content == "No results found."


def test_http_error_falls_back_like_the_other_engines(searxng, monkeypatch):
    searxng.status = 500
    _ddgs_stub(monkeypatch)
    result = WebSearchTool(engine="searxng", searxng_url=searxng.url).execute(query="q")
    assert result.metadata["fallback_from"] == "searxng"
    assert "HTTP 500" in result.metadata["fallback_reason"]


def test_timeout_falls_back(searxng, monkeypatch):
    import httpx

    real_get = httpx.get
    monkeypatch.setattr(
        httpx, "get", lambda *a, **k: real_get(*a, **{**k, "timeout": 0.2})
    )
    searxng.delay = 1.0
    _ddgs_stub(monkeypatch)
    result = WebSearchTool(engine="searxng", searxng_url=searxng.url).execute(query="q")
    assert result.metadata["fallback_from"] == "searxng"
    assert result.metadata["degraded"] is True


def test_no_url_is_an_error_the_model_reads_and_never_falls_back(monkeypatch):
    _ddgs_stub(monkeypatch, [{"title": "t", "href": "u", "body": "b"}])
    result = WebSearchTool(engine="searxng").execute(query="q")
    assert result.success is False
    assert SEARXNG_URL_ENV in result.content
    assert "fallback_from" not in result.metadata


def test_url_and_engine_come_from_the_environment(searxng, monkeypatch):
    monkeypatch.setenv(SEARXNG_URL_ENV, searxng.url)
    monkeypatch.setenv("OPENJARVIS_WEB_SEARCH_ENGINE", "searxng")
    result = WebSearchTool().execute(query="q")
    assert result.metadata["engine"] == "searxng"


def test_url_and_engine_come_from_config_toml(searxng, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        f'[tools.web_search]\nengine = "searxng"\nsearxng_url = "{searxng.url}"\n'
    )
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config))
    result = WebSearchTool().execute(query="q")
    assert result.metadata["engine"] == "searxng"


def test_a_url_alone_does_not_change_auto(searxng, monkeypatch):
    monkeypatch.setenv(SEARXNG_URL_ENV, searxng.url)
    assert WebSearchTool()._resolve_engine() == "youcom"
    assert "searxng" in WebSearchTool().spec.metadata["engines"]


def test_a_door_behind_a_website_sign_in_gets_the_device_token(monkeypatch):
    import httpx

    seen = {}

    def fake_get(url, **kwargs):
        seen["headers"] = kwargs["headers"]
        return httpx.Response(
            200, json={"results": RESULTS}, request=httpx.Request("GET", url)
        )

    door = "https://friend.example"
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", door)
    monkeypatch.setattr(httpx, "get", fake_get)
    cases = ((f"{door}/v1", "Bearer pdt_abc"), ("https://other.example", None))
    for url, expected in cases:
        WebSearchTool(engine="searxng", searxng_url=url).execute(query="q")
        assert seen["headers"].get("Authorization") == expected, url
