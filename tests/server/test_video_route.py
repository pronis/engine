"""The route that serves a video `video_generate` saved."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.routes import router  # noqa: E402
from openjarvis.tools.video_tool import save_video  # noqa: E402

MP4 = b"\x00\x00\x00\x18ftypisom" + bytes(range(256))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_serves_a_saved_video(client):
    name = save_video(MP4)
    r = client.get(f"/v1/videos/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "video/mp4"
    assert r.content == MP4


def test_range_requests_are_answered_for_seeking(client):
    name = save_video(MP4)
    r = client.get(f"/v1/videos/{name}", headers={"range": "bytes=4-7"})
    assert r.status_code == 206
    assert r.content == MP4[4:8]


def test_refuses_other_files_and_traversal(client, tmp_path):
    save_video(MP4)
    (tmp_path / "videos" / "notes.txt").write_text("secret")
    (tmp_path / "config.toml").write_text("api_key = 'secret'")
    for bad in (
        "notes.txt",
        "..%2Fconfig.toml",
        "%2E%2E%2Fconfig.toml",
        "..%2F..%2Fetc%2Fpasswd",
        f"{'0' * 32}.mp4",
        f"{'A' * 32}.mp4",
    ):
        assert client.get(f"/v1/videos/{bad}").status_code == 404, bad
