"""Tests for video_generate: it talks to the door only and keeps the MP4 on disk."""

from __future__ import annotations

import base64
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

DOOR_CODES = [
    (400, "invalid_request"),
    (401, "unauthorized"),
    (401, "invalid_api_key"),
    (403, "videos_not_shared"),
    (403, "not_a_guest"),
    (404, "box_unknown"),
    (404, "no_video_box"),
    (404, "no_video_model"),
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
    (503, "box_locked"),
    (503, "box_unreachable"),
    (504, "video_timeout"),
    (504, "box_load_timeout"),
]
# The door writes these messages for people: the tool relays them.
RELAYED = {"invalid_request", "too_large"}

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2fake-video-data"


class _Door(BaseHTTPRequestHandler):
    seen: list[dict] = []
    status = 200
    body: bytes = MP4
    ctype = "video/mp4"
    frame: bytes | None = b"\x89PNG\r\n\x1a\nframe"  # what the image route draws

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).seen.append(
            {
                "path": self.path,
                "body": body,
                "auth": self.headers.get("authorization"),
            }
        )
        status, ctype, answer = type(self).status, type(self).ctype, type(self).body
        if self.path.endswith("/images/generations") and type(self).frame is not None:
            status, ctype = 200, "application/json"
            b64 = base64.b64encode(type(self).frame).decode()
            answer = json.dumps({"data": [{"b64_json": b64}]}).encode()
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


@pytest.fixture
def door(tmp_path, monkeypatch):
    _Door.seen, _Door.status = [], 200
    _Door.frame = b"\x89PNG\r\n\x1a\nframe"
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


@pytest.fixture(autouse=True)
def media(monkeypatch):
    """What the door's listing says; never this machine's own door."""
    said: dict = {}
    monkeypatch.setattr("openjarvis.tools.video_tool.door_media_known", lambda: said)
    monkeypatch.setattr("openjarvis.tools.video_tool.door_media", lambda: said)
    return said


def test_the_model_is_told_what_the_box_can_and_cannot_make(media):
    media["video"] = {
        "inputs": {"first_frame": True, "last_frame": False},
        "limits": {"sizes": ["1280x704", "704x1280"], "seconds": 5.04, "audio": False},
    }
    spec = VideoGenerateTool().spec
    for fact in (
        "1280x704, 704x1280",
        "at most 5.04 seconds",
        "no sound",
        "cannot end on a given picture",
    ):
        assert fact in spec.description
    assert "cannot start from a picture" not in spec.description
    assert "At most 5.04." in spec.parameters["properties"]["seconds"]["description"]


class TestVideoGenerateTool:
    def test_spec(self):
        spec = VideoGenerateTool().spec
        assert spec.name == "video_generate"
        assert spec.parameters["required"] == ["prompt"]
        props = spec.parameters["properties"]
        assert set(props) == {"prompt", "size", "seconds", "image", "last_frame"}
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

    @pytest.mark.parametrize("status,code", DOOR_CODES)
    def test_each_door_code_reads_as_a_sentence(self, door, tmp_path, status, code):
        _refuse(door, status, code, "door words")
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert result.content.strip()
        assert "{" not in result.content and '"error"' not in result.content
        assert "HTTP" not in result.content
        if code in RELAYED:
            assert result.content == "door words"
        else:
            assert result.content == CODE_SENTENCES[code]
        assert not (tmp_path / "videos").exists()

    def test_the_code_list_is_populated_and_covered(self):
        codes = {code for _, code in DOOR_CODES}
        assert len(codes) >= 20
        assert codes - RELAYED <= set(CODE_SENTENCES)

    @pytest.mark.parametrize(
        "status,code,message",
        [
            (413, "too_large", "The picture is over 10 MiB (it is 12 MiB)."),
            (400, "invalid_request", "seconds must be at most 10"),
        ],
    )
    def test_the_door_message_is_relayed_for_limits_and_reasons(
        self, door, status, code, message
    ):
        _refuse(door, status, code, message)
        assert VideoGenerateTool().execute(prompt="a cat").content == message

    def test_the_boxs_own_failure_text_is_never_shown(self, door):
        _refuse(door, 502, "video_failed", "CUDA out of memory at /srv/x.py:12")
        content = VideoGenerateTool().execute(prompt="a cat").content
        assert content == (
            "The box could not make this video. Try a different prompt or picture."
        )

    def test_a_relayed_message_is_capped(self, door):
        _refuse(door, 400, "invalid_request", "a" * 5000)
        assert VideoGenerateTool().execute(prompt="a cat").content == "a" * 300

    def test_a_relayed_message_loses_tags_and_control_characters(self, door):
        _refuse(
            door, 413, "too_large", "Too big <script>alert(1)</script>\x1b[31m now\x00!"
        )
        content = VideoGenerateTool().execute(prompt="a cat").content
        assert "<" not in content and ">" not in content
        assert not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in content)
        assert "Too big" in content and "now" in content

    def test_a_relayed_message_of_only_tags_has_a_sentence(self, door):
        _refuse(door, 400, "invalid_request", "<b></b>")
        assert VideoGenerateTool().execute(prompt="a cat").content == (
            CODE_SENTENCES["invalid_request"]
        )

    def test_a_relayed_code_without_a_message_still_has_a_sentence(self, door):
        _refuse(door, 400, "invalid_request", "")
        assert VideoGenerateTool().execute(prompt="a cat").content == (
            CODE_SENTENCES["invalid_request"]
        )

    def test_unknown_code_is_a_neutral_sentence_with_the_code(self, door):
        _refuse(door, 418, "teapot", "raw upstream text")
        result = VideoGenerateTool().execute(prompt="a cat")
        assert "teapot" in result.content
        assert "raw upstream text" not in result.content

    def test_non_json_error_body(self, door):
        door.status, door.ctype, door.body = 502, "text/html", b"<html>bad gateway"
        result = VideoGenerateTool().execute(prompt="a cat")
        assert result.success is False
        assert "connection to the door dropped" in result.content
        assert "502" not in result.content and "<html" not in result.content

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
        assert seen["timeout"] == 3600  # the door's 900 s, after the wait in line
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


# ---- pictures: a video may start from a picture in the chat ---------------

from openjarvis.server import chat_pictures  # noqa: E402


def _png(tag: str = "a") -> str:
    return "data:image/png;base64," + tag * 8


def _jpg(tag: str = "b") -> str:
    return "data:image/jpeg;base64," + tag * 8


@pytest.fixture
def chat(monkeypatch):
    def put(*pictures, attached=0):
        chat_pictures.PICTURES.set(tuple(pictures))
        chat_pictures.ATTACHED.set(attached)

    put()
    return put


class TestPictures:
    def test_of_messages_is_oldest_first_and_user_only(self):
        msgs = [
            SimpleNamespace(role="user", images=["one"]),
            SimpleNamespace(role="assistant", images=["no"]),
            SimpleNamespace(role="user", images=None),
            SimpleNamespace(role="user", images=["two", "three"]),
        ]
        assert chat_pictures.of_messages(msgs) == ("one", "two", "three")

    def test_no_picture_is_text_to_video(self, door, chat):
        VideoGenerateTool().execute(prompt="x")
        assert door.seen[0]["body"] == {"prompt": "x"}

    def test_the_only_picture_is_the_start_frame_without_a_size(self, door, chat):
        chat(_png())
        result = VideoGenerateTool().execute(prompt="x")
        assert result.success is True
        assert door.seen[0]["body"] == {"prompt": "x", "image": _png()}

    def test_a_size_the_model_asked_for_is_kept(self, door, chat):
        chat(_jpg())
        VideoGenerateTool().execute(prompt="x", size="640x352")
        assert door.seen[0]["body"]["size"] == "640x352"
        assert door.seen[0]["body"]["image"] == _jpg()

    @pytest.mark.parametrize(
        "ref,want",
        [("1", 0), (1, 0), ("2", 1), ("picture 3", 2), ("latest", 2), ("last", 2)],
    )
    def test_references_pick_by_order_or_latest(self, door, chat, ref, want):
        pics = [_png("a"), _png("b"), _jpg("c")]
        chat(*pics)
        VideoGenerateTool().execute(prompt="x", image=ref)
        assert door.seen[0]["body"]["image"] == pics[want]

    def test_several_pictures_and_none_named_asks_the_model_to_name_one(
        self, door, chat
    ):
        chat(_png("a"), _png("b"))
        result = VideoGenerateTool().execute(prompt="x")
        assert result.success is False
        assert "picture 1" in result.content and "picture 2" in result.content
        assert door.seen == []

    def test_an_unknown_name_lists_the_pictures_it_can_name(self, door, chat):
        chat(_png("a"), _png("b"))
        result = VideoGenerateTool().execute(prompt="x", image="cat.png")
        assert result.success is False
        assert "cat.png" in result.content
        for word in ("picture 1", "picture 2", "latest"):
            assert word in result.content
        assert door.seen == []

    def test_a_number_past_the_last_picture_is_unknown(self, door, chat):
        chat(_png())
        result = VideoGenerateTool().execute(prompt="x", image="2")
        assert result.success is False and door.seen == []

    def test_a_picture_named_with_none_in_the_chat(self, door, chat):
        result = VideoGenerateTool().execute(prompt="x", image="1")
        assert result.success is False
        assert "no picture" in result.content.lower()
        assert door.seen == []

    def test_last_frame_passes_through_with_its_mime(self, door, chat):
        chat(_png("a"), _jpg("b"))
        VideoGenerateTool().execute(prompt="x", image="1", last_frame="2")
        body = door.seen[0]["body"]
        assert body["image"] == _png("a") and body["last_frame"] == _jpg("b")

    def test_last_frame_without_image_among_several_asks_for_both(self, door, chat):
        chat(_png("a"), _png("b"))
        result = VideoGenerateTool().execute(prompt="x", last_frame="2")
        assert result.success is False and door.seen == []

    def test_the_door_refusal_of_last_frame_reaches_the_model(self, door, chat):
        chat(_png("a"), _png("b"))
        _refuse(door, 400, "invalid_request", "It starts from one picture.")
        result = VideoGenerateTool().execute(
            prompt="x", image="1", last_frame="2"
        )
        assert result.success is False
        assert "starts from one picture" in result.content

    def test_a_picture_that_is_not_png_jpeg_or_webp_is_said_plainly(self, door, chat):
        chat("data:image/gif;base64,AAAA")
        result = VideoGenerateTool().execute(prompt="x")
        assert result.success is False and "PNG, JPEG or WebP" in result.content
        assert door.seen == []

    def test_a_bare_base64_picture_is_sent_as_jpeg(self, door, chat):
        chat("QUJDRA==")
        VideoGenerateTool().execute(prompt="x")
        assert door.seen[0]["body"]["image"] == "data:image/jpeg;base64,QUJDRA=="

    def test_spec_names_image_and_last_frame(self, chat):
        props = VideoGenerateTool().spec.parameters["properties"]
        assert {"image", "last_frame"} <= set(props)
        assert "first frame" in VideoGenerateTool().spec.description

    def test_spec_does_no_network_io(self, chat, monkeypatch):
        def boom(*a, **k):
            raise AssertionError("spec reached the network")

        monkeypatch.setattr(httpx, "get", boom)
        monkeypatch.setattr(httpx, "post", boom)
        monkeypatch.setattr("openjarvis.core.door.door_target", boom)
        props = VideoGenerateTool().spec.parameters["properties"]
        # Always declared: the door's 400 says when the box's model takes none.
        assert "box may refuse" in props["last_frame"]["description"]


def test_the_executor_waits_as_long_as_the_door_call(monkeypatch):
    # The executor's 30 s default gave up on every video while the box kept rendering.
    monkeypatch.delenv("OPENJARVIS_VIDEO_TIMEOUT_S", raising=False)
    assert VideoGenerateTool().spec.timeout_seconds > 900
    monkeypatch.setenv("OPENJARVIS_VIDEO_TIMEOUT_S", "2000")
    assert VideoGenerateTool().spec.timeout_seconds > 2000


class TestReferences:
    """Pictures given as inspiration: a first frame is drawn from them, then filmed."""

    FRAME = "data:image/png;base64," + base64.b64encode(_Door.frame).decode()

    @pytest.fixture(autouse=True)
    def draws(self, media):
        media["image"] = {"model": "m", "references": True}

    def test_named_references_are_drawn_into_the_first_frame(self, door, chat):
        chat(_png("a"), _jpg("b"), _png("c"))
        result = VideoGenerateTool().execute(prompt="a man", references=["1", "2"])
        assert result.success is True
        drawn, filmed = door.seen
        assert drawn["path"] == "/as/key/v1/images/generations"
        assert drawn["body"]["images"] == [_png("a"), _jpg("b")]
        assert drawn["body"]["size"] == "1280x704"
        assert drawn["body"]["prompt"].endswith("a man")
        assert filmed["path"] == "/as/key/v1/videos/generations"
        assert filmed["body"] == {"prompt": "a man", "image": self.FRAME}

    def test_several_pictures_in_the_message_are_references_by_default(
        self, door, chat
    ):
        chat(_png("a"), _png("b"), _png("c"), attached=2)
        assert VideoGenerateTool().execute(prompt="x").success is True
        assert door.seen[0]["body"]["images"] == [_png("b"), _png("c")]

    def test_one_picture_in_the_message_is_still_filmed_as_it_is(self, door, chat):
        chat(_png("a"), attached=1)
        VideoGenerateTool().execute(prompt="x")
        assert [s["body"] for s in door.seen] == [{"prompt": "x", "image": _png("a")}]

    def test_a_named_frame_wins_over_the_default(self, door, chat):
        chat(_png("a"), _png("b"), attached=2)
        VideoGenerateTool().execute(prompt="x", image="2")
        assert [s["body"] for s in door.seen] == [{"prompt": "x", "image": _png("b")}]

    def test_an_end_picture_goes_with_a_drawn_first_frame(self, door, chat):
        chat(_png("a"), _png("b"))
        VideoGenerateTool().execute(prompt="x", references=["1"], last_frame="2")
        assert door.seen[1]["body"]["image"] == self.FRAME
        assert door.seen[1]["body"]["last_frame"] == _png("b")

    def test_image_and_references_together_are_refused(self, door, chat):
        chat(_png("a"), _png("b"))
        result = VideoGenerateTool().execute(prompt="x", image="1", references=["2"])
        assert result.success is False and "not both" in result.content
        assert door.seen == []

    @pytest.mark.parametrize(
        "asked,sizes,want",
        [
            (None, ["1344x768", "768x1344"], "1344x768"),  # a box without the default
            (None, ["1280x704", "704x1280"], "1280x704"),
            ("704x1280", ["1280x704", "704x1280"], "704x1280"),
            ("848x480", [], "832x480"),  # the image model draws in steps of 32
            ("big", [], "1280x704"),
        ],
    )
    def test_the_frame_has_the_videos_shape(
        self, door, chat, media, asked, sizes, want
    ):
        media["video"] = {"limits": {"sizes": sizes}}
        chat(_png())
        size = {"size": asked} if asked else {}
        VideoGenerateTool().execute(prompt="x", references=["1"], **size)
        assert door.seen[0]["body"]["size"] == want
        assert door.seen[1]["body"].get("size") == asked

    def test_the_longest_prompt_fits_the_image_route(self, door, chat):
        chat(_png())
        VideoGenerateTool().execute(prompt="x" * 2000, references=["1"])
        assert len(door.seen[0]["body"]["prompt"]) == 2000
        assert len(door.seen[1]["body"]["prompt"]) == 2000

    @pytest.mark.parametrize("code", ["no_edit_model", "pictures_not_shared"])
    def test_a_refused_first_frame_ends_the_call_in_words(self, door, chat, code):
        chat(_png())
        door.frame = None
        _refuse(door, 403, code)
        result = VideoGenerateTool().execute(prompt="x", references=["1"])
        assert result.success is False
        assert result.content == CODE_SENTENCES[code]
        assert len(door.seen) == 1

    def test_an_answer_without_a_frame_is_not_filmed(self, door, chat):
        chat(_png())
        door.frame, door.ctype, door.body = None, "application/json", b"{}"
        result = VideoGenerateTool().execute(prompt="x", references=["1"])
        assert result.success is False and len(door.seen) == 1

    def test_a_box_that_draws_from_words_alone(self, door, chat, media):
        media["image"] = {"model": "m"}
        assert "references" not in VideoGenerateTool().spec.parameters["properties"]
        chat(_png("a"), _png("b"), attached=2)
        named = VideoGenerateTool().execute(prompt="x", references=["1"])
        assert named.success is False and "without `references`" in named.content
        unnamed = VideoGenerateTool().execute(prompt="x")
        assert unnamed.success is False and "picture 1" in unnamed.content
        assert door.seen == []

    def test_the_model_is_told_about_references(self):
        spec = VideoGenerateTool().spec
        assert "references" in spec.parameters["properties"]
        assert "inspiration" in spec.description
