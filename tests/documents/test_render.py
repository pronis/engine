"""The renderer turns one Markdown source into Markdown, Word and PDF."""

from __future__ import annotations

import io
import random
import string

import pytest
from docx import Document

from openjarvis.documents.render import to_docx, to_markdown, to_pdf

TITLE = "Rapport d'activité"
SAMPLE = """## Résumé

Un paragraphe avec **gras**, *italique* et `code`, plus [un lien](https://example.org/x).

### Détails

- Événement à Zürich
  - façade rénovée
- Straße gesperrt

1. Premier
2. Deuxième

| Nom | Prix | Ville |
|-----|------|-------|
| Alpha | 10 € | Zürich |
| Beta | 20 € | Liège |

---

Fin du document, 5 € au total.
"""
HEADINGS = ["Résumé", "Détails"]
CELLS = ["Nom", "Prix", "Ville", "Alpha", "10 €", "Zürich", "Beta", "20 €", "Liège"]
ACCENTS = ["Événement à Zürich", "façade", "Straße", "€"]


def _pdf_text(data: bytes) -> str:
    # Only reading the PDF back needs it, and no extra the install syncs carries it.
    pdfplumber = pytest.importorskip("pdfplumber")
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def _soup(n: int) -> str:
    rng = random.Random(7)
    return "".join(rng.choice(string.punctuation + "  \n|*_`#>-[]()") for _ in range(n))


def test_markdown_starts_with_title_once():
    out = to_markdown(TITLE, SAMPLE).decode("utf-8")
    assert out.startswith(f"# {TITLE}\n")
    assert SAMPLE.strip() in out
    again = to_markdown(TITLE, out).decode("utf-8")
    assert again.count(f"# {TITLE}") == 1


def test_docx_holds_headings_cells_accents_and_bold():
    doc = Document(io.BytesIO(to_docx(TITLE, SAMPLE)))
    heads = {
        p.text: p.style.name
        for p in doc.paragraphs
        if p.style.name.startswith(("Heading", "Title"))
    }
    for h in [TITLE, *HEADINGS]:
        assert h in heads, heads
    cells = {c.text for t in doc.tables for r in t.rows for c in r.cells}
    assert set(CELLS) <= cells
    body = "\n".join(p.text for p in doc.paragraphs)
    for a in ACCENTS:
        assert a in body + "\n" + "\n".join(cells)
    runs = [r for p in doc.paragraphs for r in p.runs]
    assert any(r.bold and r.text == "gras" for r in runs)
    assert any(r.italic and r.text == "italique" for r in runs)
    assert "(https://example.org/x)" in body
    assert sum(p.style.name == "List Bullet 2" for p in doc.paragraphs) == 1


def test_pdf_holds_headings_cells_and_accents():
    text = _pdf_text(to_pdf(TITLE, SAMPLE))
    for h in [TITLE, *HEADINGS]:
        assert h in text
    for c in CELLS:
        assert c in text
    for a in ACCENTS:
        assert a in text
    assert text.count(TITLE) == 1  # the markdown has no h1, the title is drawn once


@pytest.mark.parametrize("render", [to_markdown, to_docx, to_pdf])
@pytest.mark.parametrize(
    "markdown",
    [
        "| a | b |\n|---|\n| 1",  # unclosed table
        _soup(5000),
        "word " * 40_000,  # 200 KB
        "x" * 200_000,  # one unbreakable word
        "emoji \U0001f600 and \x00 control\x07",
        "> quote\n\n```\ncode\n```\n\n<div>html</div>\n\n![alt](http://x/y.png)",
    ],
    ids=["unclosed-table", "soup", "200kb", "one-word", "odd-chars", "misc"],
)
def test_broken_input_still_renders(render, markdown):
    assert render("T", markdown)


def test_empty_markdown_is_just_the_title():
    assert to_markdown("Only", "").decode().strip() == "# Only"
    doc = Document(io.BytesIO(to_docx("Only", "")))
    assert [p.text for p in doc.paragraphs] == ["Only"]
    assert _pdf_text(to_pdf("Only", "")).strip() == "Only"
