"""Regression: ``jarvis serve`` must exit promptly on SIGTERM.

A prior bug left the process alive well after uvicorn logged a clean
shutdown: ``AnalyticsClient.shutdown()`` called the PostHog SDK's own
``shutdown()``, which blocks on ``queue.join()`` until its background
consumer has flushed every event over the network. With no timeout, an
unreachable analytics host hung the FastAPI ``shutdown`` lifespan event —
and with it the whole process — for as long as the consumer kept retrying.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _FakeEngineHandler(BaseHTTPRequestHandler):
    """Minimal OpenAI-compatible ``/v1/models`` stub so engine discovery succeeds."""

    def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler API
        if self.path.startswith("/v1/models"):
            body = json.dumps({"data": [{"id": "testmodel"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *_args: object) -> None:  # silence request logging
        pass


@pytest.mark.slow
def test_serve_exits_promptly_on_sigterm(tmp_path: Path) -> None:
    engine_port = _free_port()
    server_port = _free_port()

    fake_engine = ThreadingHTTPServer(("127.0.0.1", engine_port), _FakeEngineHandler)
    fake_thread = threading.Thread(target=fake_engine.serve_forever, daemon=True)
    fake_thread.start()

    home = tmp_path / "home"
    home.mkdir()
    # ``_make_engine`` always passes ``config.engine.llamacpp.host`` explicitly
    # (it defaults to a non-empty string), which shadows the ``LLAMACPP_HOST``
    # env var fallback inside the engine itself — the config file is the only
    # way to point the llamacpp engine at our fake server.
    (home / "config.toml").write_text(
        f'[engine.llamacpp]\nhost = "http://127.0.0.1:{engine_port}"\n'
    )

    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(home)
    env["OPENJARVIS_NO_UPDATE_CHECK"] = "1"

    code = "from openjarvis.cli import main; main()"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            code,
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(server_port),
            "-e",
            "llamacpp",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        healthy = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pytest.fail(
                    f"jarvis serve exited early (code={proc.returncode}): "
                    f"{proc.stdout.read() if proc.stdout else ''}"
                )
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{server_port}/health", timeout=1
                )
                healthy = True
                break
            except Exception:
                time.sleep(0.5)
        assert healthy, "jarvis serve never became healthy"

        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            pytest.fail("jarvis serve did not exit within 10s of SIGTERM")
    finally:
        fake_engine.shutdown()
        fake_thread.join(timeout=5)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
