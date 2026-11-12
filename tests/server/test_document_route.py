"""The tool that makes a document, and the route serving it as Word, PDF or Markdown."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.routes import router  # noqa: E402
from openjarvis.tools.document_tool import (  # noqa: E402
    MAX_MARKDOWN,
    DocumentWriteTool,
    file_stem,
    save_document,
)

MD = "## Objet\n\nMadame, je vous écris au sujet de la **réunion**.\n\n- un\n- deux\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_the_tool_saves_the_markdown_and_names_it_for_the_chat(client):
    result = DocumentWriteTool().execute(title="Lettre à  Zoë", markdown=MD)
    assert result.success
    assert result.metadata["title"] == "Lettre à Zoë"
    r = client.get(f"/v1/documents/{result.metadata['document']}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert "réunion" in r.content.decode()
    disposition = r.headers["content-disposition"]
    assert "filename*=UTF-8''Lettre%20%C3%A0%20Zo%C3%AB.md" in disposition


@pytest.mark.parametrize(
    ("fmt", "media", "magic"),
    [
        ("docx", "application/vnd.openxmlformats-officedocument", b"PK"),
        ("pdf", "application/pdf", b"%PDF"),
    ],
)
def test_each_format_is_rendered_from_the_source(client, fmt, media, magic):
    name = save_document("Plan", MD)
    r = client.get(f"/v1/documents/{name}?format={fmt}")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(media)
    assert r.content.startswith(magic)
    assert f'filename="Plan.{fmt}"' in r.headers["content-disposition"]


def test_refuses_other_files_traversal_and_other_formats(client, tmp_path):
    name = save_document("Plan", MD)
    (tmp_path / "config.toml").write_text("api_key = 'secret'")
    bad_names = ("..%2Fconfig.toml", "%2E%2E%2Fconfig", "0" * 32, "A" * 32)
    for bad in (*bad_names, f"{name}.json"):
        assert client.get(f"/v1/documents/{bad}").status_code == 404, bad
    assert client.get(f"/v1/documents/{name}?format=exe").status_code == 400


def test_the_tool_refuses_an_empty_or_runaway_document(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    assert not DocumentWriteTool().execute(title="x", markdown="  ").success
    runaway = "a" * (MAX_MARKDOWN + 1)
    assert not DocumentWriteTool().execute(title="x", markdown=runaway).success


def test_a_file_name_every_system_accepts():
    assert file_stem('CV: "Zoë" / 2026?') == "CV Zoë 2026"
    assert file_stem("///") == "document"
