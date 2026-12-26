"""Tests for video_generate: it talks to the door only and keeps the MP4 on disk."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from openjarvis.tools.video_tool import (
    CODE_SENTENCES,
    VIDEO_NAME,
    VideoGenerateTool,
)

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2fake-video-data"


class _Door(BaseHTTPRequestHandler):
    seen: list[dict] = []
    status = 200
    body: bytes = MP4
    ctype = "video/mp4"

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).seen.append(
            {
                "path": self.path,
                "body": body,
                "auth": self.headers.get("authorization"),
            }
        )
        self.send_response(type(self).status)
        self.send_header("content-type", type(self).ctype)
        self.send_header("content-length", str(len(type(self).body)))
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *args):
        pass


@pytest.fixture
def door(tmp_path, monkeypatch):
    _Door.seen, _Door.status = [], 200
    _Door.body, _Door.ctype = MP4, "video/mp4"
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


def _refuse(door, status, code, message="door words"):
    door.status = status
    door.ctype = "application/json"
    door.body = json.dumps({"error": {"code": code, "message": message}}).encode()


class TestVideoGenerateTool:
    def test_spec(self):
        spec = VideoGenerateTool().spec
        assert spec.name == "video_generate"
        assert spec.parameters["required"] == ["prompt"]
        props = spec.parameters["properties"]
        assert set(props) == {"prompt", "size", "seconds"}
        assert "1280x704" in props["size"]["description"]

    def test_no_prompt(self):
        result = VideoGenerateTool().execute(prompt="")
        assert result.success is False
        assert "No prompt" in result.content

    def test_success_saves_the_mp4_and_names_it(self, door, tmp_path):
        result = VideoGenerateTool().execute(prompt="a boat at sea")
        assert result.success is True
        name = result.metadata["video"]
        assert VIDEO_NAME.fullmatch(name)
        assert (tmp_path / "videos" / name).read_bytes() == MP4
        sent = door.seen[0]
        assert sent["path"] == "/as/key/v1/videos/generations"
        assert sent["body"] == {"prompt": "a boat at sea"}

    def test_size_seconds_seed_pass_through(self, door):
        VideoGenerateTool().execute(prompt="x", size="640x352", seconds=3, seed=7)
        assert door.seen[0]["body"] == {
            "prompt": "x",
            "size": "640x352",
            "seconds": 3,
            "seed": 7,
        }

    def test_the_door_sign_in_token_is_sent_to_the_door(self, door, monkeypatch):
        monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
        monkeypatch.setenv(
            "OPENJARVIS_DOOR_URL", f"http://127.0.0.1:{door.server_port}"
        )
        VideoGenerateTool().execute(prompt="x")
        assert door.seen[0]["auth"] == "Bearer pdt_abc"

    @pytest.mark.parametrize(
        "status,code",
        [
            (401, "unauthorized"),
            (403, "videos_not_shared"),
            (403, "not_a_guest"),
            (404, "box_unknown"),
            (404, "no_video_box"),
            (413, "too_large"),
            (429, "daily_cap"),
            (429, "daily_media_cap"),
            (502, "video_failed"),
            (502, "video_lost"),
            (502, "box_error"),
            (502, "box_unreachable"),
            (502, "remote_unreachable"),
            (503, "queue_timeout"),
            (503, "box_key"),
            (504, "video_timeout"),
            (504, "box_load_timeout"),
        ],
    )
    def test_each_door_code_has_its_sentence(self, door, tmp_path, status, code):
        _refuse(door, status, code)
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert result.content == CODE_SENTENCES[code]
        assert not (tmp_path / "videos").exists()

    def test_every_documented_code_is_covered(self):
        documented = {
            "invalid_request", "unauthorized", "videos_not_shared", "not_a_guest",
            "box_unknown", "no_video_box", "too_large", "daily_cap",
            "daily_media_cap", "video_failed", "video_lost", "box_error",
            "box_unreachable", "remote_unreachable", "queue_timeout", "box_key",
            "video_timeout", "box_load_timeout",
        }  # fmt: skip
        assert documented - {"invalid_request"} <= set(CODE_SENTENCES)

    def test_unknown_code_falls_back_to_the_door_message(self, door):
        _refuse(door, 418, "teapot", "short and stout")
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.content == "short and stout"

    def test_invalid_request_keeps_the_limit_it_names(self, door):
        _refuse(door, 400, "invalid_request", "seconds must be at most 10")
        result = VideoGenerateTool().execute(prompt="a cat", seconds=99)
        assert result.success is False
        assert "seconds must be at most 10" in result.content

    def test_non_json_error_body(self, door):
        door.status, door.ctype, door.body = 502, "text/html", b"<html>bad gateway"
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "502" in result.content

    def test_timeout_is_a_plain_sentence(self, door, monkeypatch):
        def boom(*a, **k):
            raise httpx.ReadTimeout("slow")

        monkeypatch.setattr(httpx, "post", boom)
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "took too long" in result.content

    def test_unreachable_door(self, door, monkeypatch):
        def boom(*a, **k):
            raise httpx.ConnectError("no")

        monkeypatch.setattr(httpx, "post", boom)
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "ConnectError" in result.content

    def test_long_timeout_is_a_setting(self, door, monkeypatch):
        seen = {}
        real = httpx.post

        def spy(*a, **k):
            seen["timeout"] = k["timeout"]
            return real(*a, **k)

        monkeypatch.setattr(httpx, "post", spy)
        VideoGenerateTool().execute(prompt="x")
        assert seen["timeout"] >= 900
        monkeypatch.setenv("OPENJARVIS_VIDEO_TIMEOUT_S", "1500")
        VideoGenerateTool().execute(prompt="x")
        assert seen["timeout"] == 1500

    def test_non_mp4_answer_is_refused(self, door, tmp_path):
        door.body = b"<html>not a video at all, just a page</html>"
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "not a video" in result.content
        assert not (tmp_path / "videos").exists()

    def test_empty_answer_is_refused(self, door):
        door.body = b""
        assert VideoGenerateTool().execute(prompt="a cat").success is False

    def test_no_door_configured(self, monkeypatch):
        monkeypatch.setattr(
            "openjarvis.core.config.load_config",
            lambda *a, **k: SimpleNamespace(
                speech=SimpleNamespace(api_base=""),
                engine=SimpleNamespace(llamacpp=SimpleNamespace(host="")),
            ),
        )
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "api_base" in result.content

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
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is True
        assert door.seen[0]["path"] == "/v1/videos/generations"
        assert door.seen[0]["auth"] == "Bearer local-bearer"
        assert "local-bearer" not in result.content
