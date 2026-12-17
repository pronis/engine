"""Document tool: a document the person can save as Word, PDF or Markdown.

The model writes Markdown, which a small model writes well. The engine keeps that
source in its own folder and renders Word and PDF from it only when the person saves
(``GET /v1/documents/{name}``), so the source stays the one copy.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

#: The only names the document route serves: what ``save_document`` writes.
DOCUMENT_NAME = re.compile(r"[0-9a-f]{32}")
#: About 50 pages of text; a model stuck in a loop writes far more.
MAX_MARKDOWN = 200_000
MAX_TITLE = 200


def documents_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "documents"


def save_document(title: str, markdown: str) -> str:
    """Write the document's source into the engine's documents folder; its name."""
    folder = documents_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    tmp = folder / f".{name}.tmp"
    tmp.write_text(json.dumps({"title": title, "markdown": markdown}), encoding="utf-8")
    tmp.replace(folder / f"{name}.json")
    return name


def load_document(name: str) -> dict[str, str] | None:
    """The saved ``{"title", "markdown"}``, or None for any name ``save_document``
    did not write, so no path from a URL reaches the disk."""
    if not DOCUMENT_NAME.fullmatch(name):
        return None
    path = documents_dir() / f"{name}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "title": str(data.get("title", "")),
        "markdown": str(data.get("markdown", "")),
    }


def file_stem(title: str) -> str:
    """A file name from the title that every system accepts."""
    stem = re.sub(r"[^\w\- ]+", "", title, flags=re.UNICODE).strip()
    return re.sub(r"\s+", " ", stem)[:80] or "document"


@ToolRegistry.register("document_write")
class DocumentWriteTool(BaseTool):
    """Make a document the person can save as Word, PDF or Markdown."""

    tool_id = "document_write"
    group = "Documents and pictures"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="document_write",
            description=(
                "Make a document the user can save as Word, PDF or Markdown: use"
                " it only when they ask for a document, letter, report, CV, form,"
                " plan or anything to save, print or send, never for an ordinary"
                " answer. Write the whole document in Markdown (headings, lists,"
                " tables, bold). The document is shown to the user with its save"
                " buttons; do not repeat it in your reply, say in one or two"
                " sentences what it holds."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "The document's title, also its file name.",
                    },
                    "markdown": {
                        "type": "string",
                        "description": (
                            "The whole document in Markdown, in the user's language."
                        ),
                    },
                },
                "required": ["title", "markdown"],
            },
            category="media",
        )

    def execute(self, **params: Any) -> ToolResult:
        def fail(message: str) -> ToolResult:
            return ToolResult(
                tool_name="document_write", content=message, success=False
            )

        title = " ".join(str(params.get("title") or "").split())[:MAX_TITLE]
        markdown = str(params.get("markdown") or "")
        if not markdown.strip():
            return fail("No document text: write the document in `markdown`.")
        if len(markdown) > MAX_MARKDOWN:
            return fail(
                f"The document is over {MAX_MARKDOWN} characters;"
                " make it shorter or split it."
            )
        name = save_document(title or "Document", markdown)
        return ToolResult(
            tool_name="document_write",
            content="The document is made and shown to the user with its save buttons.",
            success=True,
            metadata={"document": name, "title": title or "Document"},
        )


__all__ = [
    "DOCUMENT_NAME",
    "DocumentWriteTool",
    "documents_dir",
    "file_stem",
    "load_document",
    "save_document",
]
