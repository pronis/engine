"""POST /v1/connectors/upload/extract: a document's whole text, nothing stored."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server import upload_router  # noqa: E402

URL = "/v1/connectors/upload/extract"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(upload_router.router)
    return TestClient(app)


def _post(client, name, data, mime="application/octet-stream"):
    return client.post(URL, files={"file": (name, data, mime)})


def test_text_file_comes_back_whole(client):
    body = "Line one.\n\nÉtude de cas: 3 500 €.\n" * 400
    r = _post(client, "notes.txt", body.encode("utf-8"))
    assert r.status_code == 200
    out = r.json()
    assert out["filename"] == "notes.txt"
    assert out["text"] == body.strip()
    assert out["chars"] == len(body.strip()) > 10_000


def test_markdown_is_decoded_as_utf8(client):
    r = _post(client, "plan.MD", "# Titre\n\nrésumé".encode())
    assert r.status_code == 200
    assert r.json()["text"] == "# Titre\n\nrésumé"


@pytest.mark.parametrize(
    "name,fn",
    [("a.pdf", "_extract_text_from_pdf"), ("a.docx", "_extract_text_from_docx")],
)
def test_pdf_and_docx_reuse_the_ingest_extractors(client, monkeypatch, name, fn):
    seen = []
    monkeypatch.setattr(
        upload_router, fn, lambda data: seen.append(data) or "  extracted  "
    )
    r = _post(client, name, b"BYTES")
    assert r.status_code == 200
    assert seen == [b"BYTES"]
    assert r.json() == {"filename": name, "text": "extracted", "chars": 9}


def test_other_types_are_415(client):
    for name in ("sheet.xlsx", "song.mp3", "noext"):
        assert _post(client, name, b"x").status_code == 415


def test_over_the_limit_is_413(client, monkeypatch):
    monkeypatch.setattr(upload_router, "_EXTRACT_MAX_BYTES", 100)
    assert _post(client, "a.txt", b"a" * 100).status_code == 200
    r = _post(client, "a.txt", b"a" * 101)
    assert r.status_code == 413


def test_default_limit_is_20_mb():
    assert upload_router._EXTRACT_MAX_BYTES == 20 * 1024 * 1024


def test_a_file_with_no_text_is_422_not_an_empty_document(client):
    assert _post(client, "blank.txt", b"  \n ").status_code == 422


def test_nothing_is_stored(client, monkeypatch):
    def boom():
        raise AssertionError("extract must not touch the knowledge store")

    monkeypatch.setattr(upload_router, "_get_store", boom)
    assert _post(client, "a.txt", b"hello").status_code == 200
