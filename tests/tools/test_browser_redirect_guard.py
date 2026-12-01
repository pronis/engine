"""A page the browser may open cannot steer it to a private address.

Security review G5 (2026-12-01): browser_navigate checked only the URL it was
given, so a public page could 302 or script the browser onto the gateway, the
tailnet or the LAN, and the tool read that page back. Real Chromium here: the
redirect hop is exactly what Playwright's ``route`` cannot see.
"""

from __future__ import annotations

import http.server
import threading

import pytest

from openjarvis.security import ssrf
from openjarvis.tools import browser

INTERNAL = "127.0.0.2"  # stands in for the gateway; 127.0.0.1 plays the public site


def _server(host: str, pages: dict, hits: list):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            hits.append(self.path)
            default = (200, {}, "<body>INTERNAL</body>")
            status, headers, body = pages.get(self.path, default)
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body.encode())

    server = http.server.HTTPServer((host, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def rig(monkeypatch):
    pytest.importorskip("playwright")
    real = ssrf.check_ssrf
    monkeypatch.setattr(
        ssrf, "check_ssrf",
        lambda url: "private" if f"//{INTERNAL}" in url else real(url.replace(
            "127.0.0.1", "93.184.215.14")),  # the "public" site passes as public
    )
    internal_hits: list = []
    internal = _server(INTERNAL, {}, internal_hits)
    secret = f"http://{INTERNAL}:{internal.server_port}/secret"
    public = _server("127.0.0.1", {
        "/redirect": (302, {"Location": secret}, ""),
        "/script": (200, {}, f'<script>location="{secret}"</script>'),
        "/img": (200, {}, f'<body>hi<img src="{secret}"></body>'),
    }, [])
    session = browser._BrowserSession()
    monkeypatch.setattr(browser, "_session", session)
    try:
        browser._browser_thread.submit(lambda: session.page).result()
    except Exception as exc:  # no Chromium on this box
        pytest.skip(f"Chromium does not launch here: {exc}")
    yield f"http://127.0.0.1:{public.server_port}", internal_hits
    browser._browser_thread.submit(session.close).result()
    internal.shutdown()
    public.shutdown()


@pytest.mark.parametrize("path", ["/redirect", "/script", "/img"])
def test_a_public_page_cannot_reach_a_private_address(rig, path: str) -> None:
    base, internal_hits = rig
    result = browser.BrowserNavigateTool().execute(url=base + path)
    if path == "/script":  # the script runs after load: give it the time
        page = browser._session.page
        browser._browser_thread.submit(lambda: page.wait_for_timeout(500)).result()
    assert internal_hits == []
    assert "INTERNAL" not in result.content


def test_a_public_page_still_loads(rig) -> None:
    base, _ = rig
    result = browser.BrowserNavigateTool().execute(url=base + "/img")
    assert result.success is True
    assert "hi" in result.content
