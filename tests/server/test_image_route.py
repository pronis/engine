"""The route that serves a picture `image_generate` saved."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.routes import router  # noqa: E402
from openjarvis.tools.image_tool import save_image  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\nfake"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_serves_a_saved_image(client):
    name = save_image(PNG)
    r = client.get(f"/v1/images/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == PNG


def test_refuses_other_files_and_traversal(client, tmp_path):
    save_image(PNG)
    (tmp_path / "images" / "notes.txt").write_text("secret")
    (tmp_path / "config.toml").write_text("api_key = 'secret'")
    for bad in (
        "notes.txt",
        "..%2Fconfig.toml",
        "%2E%2E%2Fconfig.toml",
        "..%2F..%2Fetc%2Fpasswd",
        f"{'0' * 32}.png",  # well-formed but absent
        f"{'A' * 32}.png",
    ):
        assert client.get(f"/v1/images/{bad}").status_code == 404, bad
