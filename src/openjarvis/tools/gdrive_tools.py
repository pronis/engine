"""Executable Google Drive tools (see GDriveConnector for what each may do)."""

from __future__ import annotations

from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._google import GoogleReadTool, GoogleTool
from openjarvis.tools._stubs import SinkContext


class _Drive(GoogleTool):
    connector = "openjarvis.connectors.gdrive:GDriveConnector"
    service = "Google Drive"
    group = "Google/Drive"


@ToolRegistry.register("gdrive_search_files")
class GDriveSearchTool(_Drive, GoogleReadTool):
    """Search files by words or Drive's own query syntax (GDriveConnector.search)."""

    tool_id = "gdrive_search_files"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.search(
                query=params.get("query") or "",
                max_results=params.get("max_results", 20),
            )
        )


@ToolRegistry.register("gdrive_get_document")
class GDriveGetDocumentTool(_Drive, GoogleReadTool):
    """Read the text of one Doc, Sheet or Slides file (GDriveConnector.get_document)."""

    tool_id = "gdrive_get_document"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(lambda c: c.get_document(file_id=params.get("file_id")))


@ToolRegistry.register("gdrive_list_recent")
class GDriveListRecentTool(_Drive, GoogleReadTool):
    """List recently modified files (GDriveConnector.list_recent)."""

    tool_id = "gdrive_list_recent"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.list_recent(
                file_type=str(params.get("file_type") or ""),
                max_results=params.get("max_results", 20),
            )
        )


@ToolRegistry.register("gdrive_save")
class GDriveSaveTool(_Drive):
    """Save text as a NEW Google Doc; never edits a file (GDriveConnector.save)."""

    tool_id = "gdrive_save"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.save(
                name=params.get("name"),
                text=params.get("text"),
                folder=params.get("folder") or "",
            )
        )

    def sink_target(self, params: dict, context: SinkContext) -> str | None:
        return self._connector().save_target_risk(params.get("folder") or "")


@ToolRegistry.register("gdrive_bin")
class GDriveBinTool(_Drive):
    """Move one file to the bin folder; never deletes (GDriveConnector.bin)."""

    tool_id = "gdrive_bin"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(lambda c: c.bin(file_id=params.get("file_id")))


class _DocEdit(_Drive):
    """A Doc edit carries content into that Doc: risky unless it is private."""

    def sink_target(self, params: dict, context: SinkContext) -> str | None:
        return self._connector().edit_target_risk(params.get("file_id"))


@ToolRegistry.register("gdocs_append")
class GDocsAppendTool(_DocEdit):
    """Add text at the end of a Google Doc (GDriveConnector.append)."""

    tool_id = "gdocs_append"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.append(file_id=params.get("file_id"), text=params.get("text"))
        )


@ToolRegistry.register("gdocs_replace")
class GDocsReplaceTool(_DocEdit):
    """Replace one exact passage of a Google Doc (GDriveConnector.replace)."""

    tool_id = "gdocs_replace"

    def execute(self, **params: Any) -> ToolResult:
        return self._call(
            lambda c: c.replace(
                file_id=params.get("file_id"),
                find=params.get("find"),
                replace=params.get("replace"),
            )
        )
