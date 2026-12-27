"""Tests for image_generate: it talks to the door only and keeps the PNG on disk."""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from openjarvis.tools.image_tool import IMAGE_NAME, ImageGenerateTool

PNG = b"\x89PNG\r\n\x1a\nfake-image-data"


class _Door(BaseHTTPRequestHandler):
    seen: list[dict] = []
    status = 200
    reply: dict = {}

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).seen.append(
            {
                "path": self.path,
                "body": body,
                "auth": self.headers.get("authorization"),
            }
        )
        data = json.dumps(type(self).reply).encode()
        self.send_response(type(self).status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A fake door on loopback; the engine's home and speech api_base point at it."""
    _Door.seen, _Door.status = [], 200
    _Door.reply = {"created": 1, "data": [{"b64_json": base64.b64encode(PNG).decode()}]}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Door)
    _Door.server_port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    api_base = f"http://127.0.0.1:{server.server_port}/as/key/v1"
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda *a, **k: SimpleNamespace(speech=SimpleNamespace(api_base=api_base)),
    )
    yield _Door
    server.shutdown()


class TestImageGenerateTool:
    def test_spec(self):
        spec = ImageGenerateTool().spec
        assert spec.name == "image_generate"
        assert spec.parameters["required"] == ["prompt"]
        assert "512x512" in spec.parameters["properties"]["size"]["description"]
        assert "provider" not in spec.parameters["properties"]

    def test_no_prompt(self):
        result = ImageGenerateTool().execute(prompt="")
        assert result.success is False
        assert "No prompt" in result.content

    def test_success_saves_the_png_and_returns_short_text(self, door, tmp_path):
        result = ImageGenerateTool().execute(prompt="a cat on a mat")
        assert result.success is True
        assert result.content == "The image is generated and shown to the user."
        name = result.metadata["image"]
        assert IMAGE_NAME.fullmatch(name)
        assert (tmp_path / "images" / name).read_bytes() == PNG
        sent = door.seen[0]
        assert sent["path"] == "/as/key/v1/images/generations"
        assert sent["body"] == {
            "prompt": "a cat on a mat",
            "size": "512x512",
            "n": 1,
            "response_format": "b64_json",
        }

    def test_the_door_sign_in_token_is_sent_to_the_door(self, door, monkeypatch):
        monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
        monkeypatch.setenv(
            "OPENJARVIS_DOOR_URL", f"http://127.0.0.1:{door.server_port}"
        )
        ImageGenerateTool().execute(prompt="x")
        assert door.seen[0]["auth"] == "Bearer pdt_abc"

    def test_no_token_for_another_address(self, door, monkeypatch):
        monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
        monkeypatch.setenv("OPENJARVIS_DOOR_URL", "https://friend.example")
        ImageGenerateTool().execute(prompt="x")
        assert door.seen[0]["auth"] is None

    def test_size_passes_through(self, door):
        ImageGenerateTool().execute(prompt="x", size="768x512")
        assert door.seen[0]["body"]["size"] == "768x512"

    def test_door_refusal_surfaces_its_message(self, door, tmp_path):
        door.status = 403
        door.reply = {
            "error": {
                "message": "the owner does not lend images",
                "code": "images_not_shared",
            }
        }
        result = ImageGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert result.content == "the owner does not lend images"
        assert not (tmp_path / "images").exists()

    def test_answer_without_an_image_fails(self, door):
        door.reply = {"data": []}
        result = ImageGenerateTool().execute(prompt="a cat")
        assert result.success is False

    def test_no_door_configured_never_reaches_a_cloud(self, monkeypatch):
        monkeypatch.setattr(
            "openjarvis.core.config.load_config",
            lambda *a, **k: SimpleNamespace(
                speech=SimpleNamespace(api_base=""),
                engine=SimpleNamespace(llamacpp=SimpleNamespace(host="")),
            ),
        )
        result = ImageGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "api_base" in result.content
        assert "llamacpp" in result.content

    def test_no_door_posts_to_the_local_proxy_with_the_bearer(self, door, monkeypatch):
        host = f"http://127.0.0.1:{door.server_port}/"
        monkeypatch.setattr(
            "openjarvis.core.config.load_config",
            lambda *a, **k: SimpleNamespace(
                speech=SimpleNamespace(api_base=""),
                engine=SimpleNamespace(llamacpp=SimpleNamespace(host=host)),
            ),
        )
        monkeypatch.setenv("LLAMACPP_API_KEY", "local-bearer")
        result = ImageGenerateTool().execute(prompt="a cat")
        assert result.success is True
        assert door.seen[0]["path"] == "/v1/images/generations"
        assert door.seen[0]["auth"] == "Bearer local-bearer"
        assert "local-bearer" not in result.content

    def test_a_door_is_called_without_the_bearer(self, door, monkeypatch):
        monkeypatch.setenv("LLAMACPP_API_KEY", "local-bearer")
        ImageGenerateTool().execute(prompt="a cat")
        assert door.seen[0]["path"] == "/as/key/v1/images/generations"
        assert door.seen[0]["auth"] is None

    def test_to_openai_function(self):
        fn = ImageGenerateTool().to_openai_function()
        assert fn["function"]["name"] == "image_generate"


def test_the_executor_waits_as_long_as_the_door_call():
    # A large or queued picture passes the executor's 30 s default.
    assert ImageGenerateTool().spec.timeout_seconds > 240
