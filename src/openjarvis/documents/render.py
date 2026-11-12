"""Render Markdown plus a title to Markdown, Word and PDF bytes.

The Markdown is the one stored copy; Word and PDF are rendered from it on
request. Both renderers walk the same block list so there is one parser and
the two files cannot drift apart. Anything the parser does not know becomes
plain text rather than an error: the text comes from a model.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

from markdown_it import MarkdownIt

_FONTS = Path(__file__).parent / "fonts"
_DEFAULT_TITLE = "Untitled"

# (text, bold, italic, code)
Run = Tuple[str, bool, bool, bool]


@dataclass
class Block:
    kind: str  # heading | para | item | table | hr | code
    runs: List[Run] = field(default_factory=list)
    level: int = 0  # heading level, or list depth for an item
    marker: str = ""  # item bullet or "1." ; empty on a continuation paragraph
    rows: List[List[List[Run]]] = field(default_factory=list)  # table, row 0 = header
    text: str = ""  # code block body


# XML 1.0 (Word) rejects these; a model can emit them, so strip once up front.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _clean(text: str) -> str:
    return _CONTROL.sub("", text)


def _inline_runs(token) -> List[Run]:
    runs: List[Run] = []
    bold = italic = 0
    link_href: List[str] = []
    link_start: List[int] = []

    def add(text: str, code: bool = False) -> None:
        if text:
            runs.append((text, bold > 0, italic > 0, code))

    for ch in token.children or []:
        t = ch.type
        if t == "strong_open":
            bold += 1
        elif t == "strong_close":
            bold = max(0, bold - 1)
        elif t == "em_open":
            italic += 1
        elif t == "em_close":
            italic = max(0, italic - 1)
        elif t == "link_open":
            link_href.append(str(ch.attrGet("href") or ""))
            link_start.append(len(runs))
        elif t == "link_close":
            href = link_href.pop() if link_href else ""
            start = link_start.pop() if link_start else len(runs)
            label = "".join(r[0] for r in runs[start:])
            if href and href != label:
                add(f" ({href})")
        elif t == "code_inline":
            add(ch.content, code=True)
        elif t == "softbreak":
            add(" ")
        elif t == "hardbreak":
            add("\n")
        elif t == "image":
            add(ch.content)
        else:
            add(ch.content)
    return runs


def parse(markdown: str) -> List[Block]:
    try:
        tokens = MarkdownIt("commonmark").enable("table").parse(_clean(markdown))
    except Exception:  # never fail on odd input: keep the text as a paragraph
        return [Block("para", [(_clean(markdown), False, False, False)])]

    blocks: List[Block] = []
    lists: List[List] = []  # [ordered, counter]
    marker = ""
    table: Block | None = None
    row: List[List[Run]] | None = None
    i = 0
    while i < len(tokens):
        tk = tokens[i]
        t = tk.type
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        inline = nxt if nxt is not None and nxt.type == "inline" else None
        if t == "heading_open" and inline:
            level = min(int(tk.tag[1:]), 3)
            blocks.append(Block("heading", _inline_runs(inline), level=level))
        elif t in ("bullet_list_open", "ordered_list_open"):
            lists.append([t == "ordered_list_open", 0])
        elif t in ("bullet_list_close", "ordered_list_close"):
            if lists:
                lists.pop()
        elif t == "list_item_open" and lists:
            lists[-1][1] += 1
            marker = f"{lists[-1][1]}." if lists[-1][0] else "•"
        elif t == "paragraph_open" and inline:
            if lists:
                depth = len(lists) - 1
                blocks.append(
                    Block("item", _inline_runs(inline), level=depth, marker=marker)
                )
                marker = ""
            else:
                blocks.append(Block("para", _inline_runs(inline)))
        elif t in ("fence", "code_block"):
            blocks.append(Block("code", text=tk.content.rstrip("\n")))
        elif t == "hr":
            blocks.append(Block("hr"))
        elif t == "html_block":
            blocks.append(Block("para", [(tk.content.strip(), False, False, False)]))
        elif t == "table_open":
            table = Block("table")
        elif t == "table_close":
            if table is not None and table.rows:
                blocks.append(table)
            table = None
        elif t == "tr_open":
            row = []
        elif t == "tr_close":
            if table is not None and row is not None:
                table.rows.append(row)
            row = None
        elif t in ("th_open", "td_open") and row is not None:
            row.append(_inline_runs(inline) if inline else [])
        i += 1
    return blocks


def _title(title: str) -> str:
    return _clean(title).strip() or _DEFAULT_TITLE


def _body_blocks(title: str, markdown: str) -> List[Block]:
    # The title is drawn once as the document heading; a leading h1 that repeats
    # it would print it twice.
    blocks = parse(markdown)
    if blocks and blocks[0].kind == "heading" and blocks[0].level == 1:
        if "".join(r[0] for r in blocks[0].runs).strip() == title:
            blocks = blocks[1:]
    return blocks


def _flat(runs: List[Run]) -> str:
    return "".join(r[0] for r in runs)


def to_markdown(title: str, markdown: str) -> bytes:
    title = _title(title)
    body = markdown.strip("\n")
    first = body.split("\n", 1)[0].strip()
    if first != f"# {title}":
        body = f"# {title}\n\n{body}" if body else f"# {title}"
    return (body + "\n").encode("utf-8")


# --- Word -------------------------------------------------------------------


def to_docx(title: str, markdown: str) -> bytes:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches

    title = _title(title)
    doc = Document()
    doc.add_heading(title, 0)

    def put(par, runs: List[Run], force_bold: bool = False) -> None:
        for text, b, it, code in runs:
            r = par.add_run(text)
            r.bold = b or force_bold or None
            r.italic = it or None
            if code:
                r.font.name = "Courier New"

    for b in _body_blocks(title, markdown):
        if b.kind == "heading":
            put(doc.add_heading("", b.level), b.runs)
        elif b.kind == "para":
            put(doc.add_paragraph(), b.runs)
        elif b.kind == "item":
            if b.marker == "•":
                name = "List Bullet" if b.level == 0 else "List Bullet 2"
                par = doc.add_paragraph(style=name)
            else:
                # Typed numbers: the built-in style keeps counting across lists.
                par = doc.add_paragraph()
                par.paragraph_format.left_indent = Inches(0.25 * (b.level + 1))
                if b.marker:
                    par.add_run(b.marker + " ")
            put(par, b.runs)
        elif b.kind == "code":
            par = doc.add_paragraph()
            r = par.add_run(b.text)
            r.font.name = "Courier New"
        elif b.kind == "hr":
            par = doc.add_paragraph()
            bottom = OxmlElement("w:bottom")
            attrs = (
                ("val", "single"),
                ("sz", "6"),
                ("space", "1"),
                ("color", "808080"),
            )
            for k, v in attrs:
                bottom.set(qn(f"w:{k}"), v)
            borders = OxmlElement("w:pBdr")
            borders.append(bottom)
            par._p.get_or_add_pPr().append(borders)
        elif b.kind == "table":
            ncols = max(len(r) for r in b.rows) or 1
            tbl = doc.add_table(rows=len(b.rows), cols=ncols)
            tbl.style = "Table Grid"
            for ri, rrow in enumerate(b.rows):
                for ci, cell_runs in enumerate(rrow):
                    put(tbl.cell(ri, ci).paragraphs[0], cell_runs, force_bold=ri == 0)
            doc.add_paragraph()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --- PDF --------------------------------------------------------------------

_SIZES = {1: 18, 2: 15, 3: 12.5}
_BODY = 11


def to_pdf(title: str, markdown: str) -> bytes:
    from fpdf import FPDF

    title = _title(title)
    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, 20)
    # Bold-italic reuses the bold face: one fewer bundled font.
    pdf.add_font("DejaVu", "", str(_FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(_FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_font("DejaVu", "I", str(_FONTS / "DejaVuSans-Oblique.ttf"))
    pdf.add_font("DejaVu", "BI", str(_FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_page()
    # Glyphs DejaVu lacks (emoji) become "?" instead of fpdf2 warning per character.
    cmap = getattr(pdf.fonts.get("dejavu"), "cmap", None) or {}

    def safe(text: str) -> str:
        if not cmap:
            return text
        return "".join(c if c in "\n\t" or ord(c) in cmap else "?" for c in text)

    def style(bold: bool, italic: bool) -> str:
        return ("B" if bold else "") + ("I" if italic else "")

    def write(
        runs: List[Run], size: float, bold: bool = False, line: float | None = None
    ) -> None:
        h = line or size * 0.5
        for text, b, it, code in runs:
            pdf.set_font("DejaVu", style(b or bold, it), size)
            pdf.set_text_color(90, 90, 90) if code else pdf.set_text_color(0, 0, 0)
            pdf.write(h, safe(text))
        pdf.set_text_color(0, 0, 0)
        pdf.ln(h)

    pdf.set_font("DejaVu", "B", 22)
    pdf.multi_cell(0, 10, safe(title), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    prev = ""
    for b in _body_blocks(title, markdown):
        if prev == "item" and b.kind != "item":
            pdf.ln(3)  # air after a list
        prev = b.kind
        if b.kind == "heading":
            pdf.ln(3)
            size = _SIZES[b.level]
            write(b.runs, size, bold=True, line=size * 0.55)
            pdf.ln(1)
        elif b.kind == "para":
            write(b.runs, _BODY, line=6)
            pdf.ln(2)
        elif b.kind == "item":
            indent = 5 + 7 * b.level
            pdf.set_x(pdf.l_margin + indent)
            pdf.set_font("DejaVu", "", _BODY)
            pdf.cell(6, 6, safe(b.marker))
            old = pdf.l_margin
            pdf.l_margin = old + indent + 6  # hanging indent for wrapped lines
            pdf.set_x(pdf.l_margin)
            write(b.runs, _BODY, line=6)
            pdf.l_margin = old
            pdf.set_x(old)
        elif b.kind == "code":
            pdf.set_font("DejaVu", "", 9.5)
            pdf.set_fill_color(240, 240, 240)
            pdf.multi_cell(0, 5, safe(b.text), fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif b.kind == "hr":
            pdf.ln(2)
            y = pdf.get_y()
            pdf.set_draw_color(160, 160, 160)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(4)
        elif b.kind == "table":
            ncols = max(len(r) for r in b.rows) or 1
            pdf.set_font("DejaVu", "", 10)
            with pdf.table(first_row_as_headings=True, line_height=6) as tbl:
                for rrow in b.rows:
                    row = tbl.row()
                    for ci in range(ncols):
                        row.cell(safe(_flat(rrow[ci])) if ci < len(rrow) else "")
            pdf.ln(3)
    return bytes(pdf.output())
