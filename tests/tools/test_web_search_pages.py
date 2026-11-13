"""``[tools.web_search] reading``: snippets (today's output) or pages."""

from __future__ import annotations

import socket
import sys
import threading
import time
from unittest.mock import MagicMock

import pytest

from openjarvis.tools import web_search
from openjarvis.tools.web_search import WebSearchTool

ROWS = [
    {"title": f"T{i}", "href": f"https://s{i}.test/", "body": f"B{i}"}
    for i in range(1, 6)
]
SNIPPETS = "\n\n---\n\n".join(
    f"### T{i}\nSource: https://s{i}.test/\nSummary: B{i}" for i in range(1, 6)
)
QUERY = "faster whisper maintainer"
RELEVANT = "the faster whisper library is maintained by Guillaume Klein " * 5
OTHER = "recipe for chocolate cake with flour butter sugar and eggs " * 5


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("OPENJARVIS_WEB_SEARCH_ENGINE", "OPENJARVIS_SEARXNG_URL"):
        monkeypatch.delenv(name, raising=False)
    ddgs = MagicMock()
    ddgs.text.return_value = list(ROWS)
    module = MagicMock()
    module.DDGS.return_value = ddgs
    monkeypatch.setitem(sys.modules, "ddgs", module)


def _fetch(monkeypatch, pages):
    """``pages`` maps URL to text, or to an exception to raise."""
    seen = []

    def fake(url, max_chars=6000, deadline=None):
        seen.append(url)
        page = pages[url]
        if isinstance(page, str):
            page = page[:max_chars]
        if isinstance(page, Exception):
            raise page
        return page

    monkeypatch.setattr(WebSearchTool, "_fetch_url", staticmethod(fake))
    return seen


def _tool(**kw):
    return WebSearchTool(engine="duckduckgo", **kw)


def test_snippets_is_the_default_and_the_output_is_unchanged(monkeypatch):
    seen = _fetch(monkeypatch, {})
    result = _tool().execute(query=QUERY)
    assert result.content == SNIPPETS
    assert result.metadata == {"engine": "duckduckgo"}
    assert seen == []


def test_pages_keeps_a_relevant_new_page_and_skips_an_off_topic_one(monkeypatch):
    _fetch(
        monkeypatch,
        {
            "https://s1.test/": RELEVANT,
            "https://s2.test/": OTHER,
            "https://s3.test/": RELEVANT,  # a mirror: nothing new
            "https://s4.test/": OTHER,
            "https://s5.test/": OTHER,
        },
    )
    result = _tool(reading="pages").execute(query=QUERY)
    assert (
        result.content
        == SNIPPETS + f"\n\n---\n\n### Page text\nSource: https://s1.test/\n{RELEVANT}"
    )
    meta = result.metadata
    assert meta["reading"] == "pages"
    assert meta["kept"] == ["https://s1.test/"]
    assert meta["read"] == ["https://s1.test/", "https://s2.test/", "https://s3.test/"]
    assert meta["skipped"] == []
    assert "urls" not in meta


def test_pages_stops_after_two_quiet_pages_in_a_row(monkeypatch):
    seen = _fetch(
        monkeypatch,
        {
            "https://s1.test/": OTHER,
            "https://s2.test/": OTHER,
            "https://s3.test/": RELEVANT,
        },
    )
    result = _tool(reading="pages").execute(query=QUERY)
    assert seen == ["https://s1.test/", "https://s2.test/"]
    assert result.metadata["kept"] == []
    assert result.content == SNIPPETS


def test_a_kept_page_resets_the_quiet_count(monkeypatch):
    seen = _fetch(
        monkeypatch,
        {
            "https://s1.test/": OTHER,
            "https://s2.test/": RELEVANT,
            "https://s3.test/": OTHER,
            "https://s4.test/": OTHER,
            "https://s5.test/": RELEVANT,
        },
    )
    result = _tool(reading="pages").execute(query=QUERY)
    assert seen == [f"https://s{i}.test/" for i in range(1, 5)]
    assert result.metadata["kept"] == ["https://s2.test/"]


def test_pages_respects_max_results(monkeypatch):
    pages = {
        f"https://s{i}.test/": f"whisper {w} " * 20
        for i, w in enumerate(["alpha", "bravo", "charlie", "delta", "echo"], 1)
    }
    seen = _fetch(monkeypatch, pages)
    result = _tool(reading="pages").execute(query=QUERY, max_results=2)
    assert seen == ["https://s1.test/", "https://s2.test/"]
    assert result.metadata["kept"] == seen


def test_a_fetch_error_is_skipped_with_its_reason_and_is_not_quiet(monkeypatch):
    seen = _fetch(
        monkeypatch,
        {
            "https://s1.test/": ValueError("blocked by SSRF check"),
            "https://s2.test/": "[This URL points to a PDF file which cannot be read]",
            "https://s3.test/": OTHER,
            "https://s4.test/": RELEVANT,
        },
    )
    result = _tool(reading="pages", quiet_pages=2).execute(query=QUERY, max_results=4)
    assert seen == [f"https://s{i}.test/" for i in range(1, 5)]
    assert result.metadata["skipped"] == [
        {"url": "https://s1.test/", "reason": "ValueError: blocked by SSRF check"},
        {"url": "https://s2.test/", "reason": "PDF, not readable"},
    ]
    assert result.metadata["kept"] == ["https://s4.test/"]


def test_the_total_budget_stops_reading(monkeypatch):
    seen = _fetch(
        monkeypatch,
        {
            f"https://s{i}.test/": f"whisper {w} " * 100
            for i, w in enumerate(["alpha", "bravo", "charlie", "delta", "echo"], 1)
        },
    )
    _tool(reading="pages", page_chars=20).execute(query=QUERY)
    assert len(seen) == 4  # 4 pages of 20 chars reach the 4 x page_chars budget


def test_an_unknown_reading_falls_back_to_snippets(monkeypatch, caplog):
    seen = _fetch(monkeypatch, {})
    result = _tool(reading="everything").execute(query=QUERY)
    assert "Unknown web search reading" in caplog.text
    assert result.content == SNIPPETS
    assert seen == []


def test_reading_comes_from_the_config_when_not_passed(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[tools.web_search]\nreading = "pages"\nquiet_pages = 1\n')
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(cfg))
    seen = _fetch(monkeypatch, {f"https://s{i}.test/": OTHER for i in range(1, 6)})
    _tool().execute(query=QUERY)
    assert seen == ["https://s1.test/"]


def test_page_text_keeps_the_article_not_the_site_menu():
    html = (
        "<html><head><title>Brussels</title><style>p{}</style></head><body>"
        "<header>Jump to content Main menu</header>"
        "<nav><a>Donate</a> <a>Log in</a></nav>"
        "<main><h1>Brussels</h1><p>Brussels has 1.2 million people.</p>"
        "<aside>Related articles</aside></main>"
        "<footer>Privacy policy</footer></body></html>"
    )
    assert WebSearchTool._html_text(html) == "Brussels Brussels has 1.2 million people."


def test_page_text_without_main_drops_menus_and_keeps_the_body():
    html = "<body><nav>Home About</nav><p>Body text</p><script>x=1</script></body>"
    assert WebSearchTool._html_text(html) == "Body text"


def test_page_text_falls_back_when_a_menu_is_never_closed():
    assert WebSearchTool._html_text("<nav>only <p>text here") == "only text here"


def _server(reply):
    """A local site run by ``reply(conn)``; returns its URL."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()

    def serve():
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            threading.Thread(target=reply, args=(conn,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{sock.getsockname()[1]}/", sock


def _never_answers(conn):
    time.sleep(30)
    conn.close()


def _trickles(conn):
    conn.recv(4096)
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n")
    try:
        for _ in range(300):
            conn.sendall(b"x")
            time.sleep(0.1)
    except OSError:
        pass
    conn.close()


@pytest.fixture
def _local(monkeypatch):
    monkeypatch.setattr(web_search, "check_ssrf", lambda url: None)
    monkeypatch.setattr(web_search, "PAGE_FETCH_S", 1.0)


@pytest.mark.parametrize("reply", [_never_answers, _trickles])
def test_a_page_that_never_finishes_is_given_up_on_at_the_deadline(_local, reply):
    url, sock = _server(reply)
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="did not answer within 1 s"):
        WebSearchTool._fetch_url(url)
    sock.close()
    assert time.monotonic() - started < 2.5


def test_a_url_that_never_answers_tells_the_model_not_to_retry(_local):
    url, sock = _server(_never_answers)
    result = _tool().execute(query=url)
    sock.close()
    assert not result.success
    assert "did not answer within 1 s" in result.content
    assert "Do not fetch it again" in result.content


def test_a_hanging_page_keeps_the_search_and_the_pages_already_read(monkeypatch):
    monkeypatch.setattr(web_search, "PAGE_READ_S", 0.5)

    def fake(url, max_chars=6000, deadline=None):
        if url == "https://s1.test/":
            return RELEVANT
        time.sleep(max(0.0, deadline - time.monotonic()))
        raise TimeoutError("the page did not answer within 1 s")

    monkeypatch.setattr(WebSearchTool, "_fetch_url", staticmethod(fake))
    started = time.monotonic()
    result = _tool(reading="pages", quiet_pages=5).execute(query=QUERY)
    assert time.monotonic() - started < 1.5
    assert result.success
    assert result.content.startswith(SNIPPETS)
    assert result.metadata["kept"] == ["https://s1.test/"]
    assert result.metadata["read"] == ["https://s1.test/", "https://s2.test/"]
