"""GET /v1/models carries the door's picture/video block, and never fails for it."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core import door as door_mod  # noqa: E402
from openjarvis.server.routes import router  # noqa: E402

MEDIA = {
    "image": {"model": "Z", "running": True, "available": True},
    "video": {"model": "Wan", "running": False, "available": False},
}


class _Door(BaseHTTPRequestHandler):
    seen: list[dict] = []
    status = 200
    reply: dict = {}
    delay = 0.0

    def do_GET(self):  # noqa: N802
        type(self).seen.append(
            {"path": self.path, "auth": self.headers.get("authorization")}
        )
        time.sleep(type(self).delay)
        data = json.dumps(type(self).reply).encode()
        self.send_response(type(self).status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def door(monkeypatch):
    _Door.seen, _Door.status, _Door.delay = [], 200, 0.0
    _Door.reply = {"object": "list", "data": [], "media": MEDIA}
    door_mod._media_cache.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Door)
    _Door.server_port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api_base = f"http://127.0.0.1:{server.server_port}/as/key/v1"
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda *a, **k: SimpleNamespace(speech=SimpleNamespace(api_base=api_base)),
    )
    yield _Door
    server.shutdown()
    door_mod._media_cache.clear()


@pytest.fixture
def client():
    engine = MagicMock()
    engine.list_models.return_value = ["test-model"]
    app = FastAPI()
    app.include_router(router)
    app.state.engine = engine
    app.state.model = "test-model"
    return TestClient(app)


def test_listing_carries_the_door_media_block(door, client):
    body = client.get("/v1/models").json()
    assert body["media"] == MEDIA
    assert [m["id"] for m in body["data"]] == ["test-model"]
    assert door.seen[0]["path"] == "/as/key/v1/models"


def test_a_second_listing_within_the_cache_makes_no_door_call(door, client):
    client.get("/v1/models")
    client.get("/v1/models")
    assert len(door.seen) == 1


def test_the_cache_expires(door, client, monkeypatch):
    client.get("/v1/models")
    monkeypatch.setattr(door_mod, "MEDIA_CACHE_S", 0.0)
    client.get("/v1/models")
    # The refresh runs in the background: wait for its door call.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and len(door.seen) < 2:
        time.sleep(0.05)
    assert len(door.seen) == 2


@pytest.mark.parametrize(
    "status,reply",
    [
        (500, {"error": {"code": "box_error", "message": "x"}}),
        (200, {"object": "list", "data": []}),  # an older door: no media key
        (200, {"media": "nonsense"}),
    ],
)
def test_a_door_without_media_leaves_the_key_out(door, client, status, reply):
    door.status, door.reply = status, reply
    r = client.get("/v1/models")
    assert r.status_code == 200
    assert "media" not in r.json()
    assert [m["id"] for m in r.json()["data"]] == ["test-model"]


def test_a_slow_door_does_not_hold_the_listing(door, client, monkeypatch):
    monkeypatch.setattr(door_mod, "MEDIA_TIMEOUT_S", 0.3)
    door.delay = 1.5
    started = time.monotonic()
    r = client.get("/v1/models")
    assert time.monotonic() - started < 1.2
    assert r.status_code == 200 and "media" not in r.json()


def test_a_slow_door_answers_the_next_listing(door, client, monkeypatch):
    # A door asking a friend's offline box waits out its own listing timeout (3 s)
    # first: the fetch outlives the listing's wait and lands for the next one.
    monkeypatch.setattr(door_mod, "MEDIA_TIMEOUT_S", 0.2)
    door.delay = 0.5
    assert "media" not in client.get("/v1/models").json()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not door_mod._media_cache:
        time.sleep(0.05)
    assert client.get("/v1/models").json()["media"] == MEDIA
    assert len(door.seen) == 1


def test_an_expired_answer_is_served_while_it_refreshes(door, client, monkeypatch):
    monkeypatch.setattr(door_mod, "MEDIA_TIMEOUT_S", 0.2)
    door.delay = 1.0
    url = f"http://127.0.0.1:{door.server_port}/as/key/v1/models"
    old = {"image": {"model": "old", "running": True, "available": True}}
    door_mod._media_cache[url] = (time.monotonic() - door_mod.MEDIA_CACHE_S - 1, old)
    started = time.monotonic()
    r = client.get("/v1/models")
    assert time.monotonic() - started < 0.8
    assert r.json()["media"] == old
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and door_mod._media_cache[url][1] == old:
        time.sleep(0.05)
    assert client.get("/v1/models").json()["media"] == MEDIA


def test_a_door_that_is_down_leaves_the_key_out(client, monkeypatch):
    door_mod._media_cache.clear()
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda *a, **k: SimpleNamespace(
            speech=SimpleNamespace(api_base="http://127.0.0.1:9/as/k/v1")
        ),
    )
    r = client.get("/v1/models")
    assert r.status_code == 200 and "media" not in r.json()


def test_no_door_configured_leaves_the_key_out(client, monkeypatch):
    door_mod._media_cache.clear()
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda *a, **k: SimpleNamespace(
            speech=SimpleNamespace(api_base=""),
            engine=SimpleNamespace(llamacpp=SimpleNamespace(host="")),
        ),
    )
    r = client.get("/v1/models")
    assert r.status_code == 200 and "media" not in r.json()


def test_owner_engine_asks_the_local_proxy_with_its_bearer(door, client, monkeypatch):
    host = f"http://127.0.0.1:{door.server_port}"
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda *a, **k: SimpleNamespace(
            speech=SimpleNamespace(api_base=""),
            engine=SimpleNamespace(llamacpp=SimpleNamespace(host=host)),
        ),
    )
    monkeypatch.setenv("LLAMACPP_API_KEY", "local-bearer")
    body = client.get("/v1/models").json()
    assert body["media"] == MEDIA
    # shared=only: the full listing would load an unloaded model on the owner's box.
    assert door.seen[0] == {
        "path": "/v1/models?shared=only",
        "auth": "Bearer local-bearer",
    }
