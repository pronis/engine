"""Tools primitive — tool system with ABC interface and built-in tools."""

from __future__ import annotations

import importlib
import logging

from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

logger = logging.getLogger(__name__)

# Import built-in tools to trigger @ToolRegistry.register() decorators.
# Each is wrapped in try/except so the package loads even before the
# individual tool modules are created or if optional dependencies are missing.
_BUILTIN_TOOL_MODULES = (
    "calculator",
    "think",
    "read_document",
    "compare_documents",
    "retrieval",
    "llm_tool",
    "file_read",
    "web_search",
    "weather",
    "fx_macro",
    "code_interpreter",
    "code_interpreter_docker",
    "repl",
    "storage_tools",
    "mcp_adapter",
    "channel_tools",
    "http_request",
    "docker_shell_exec",
    "shell_exec",
    "memory_manage",
    "remember",
    "user_profile_manage",
    "skill_manage",
    "file_write",
    "apply_patch",
    "git_tool",
    "db_query",
    "pdf_tool",
    "image_tool",
    "video_tool",
    "document_tool",
    "audio_tool",
    "knowledge_tools",
    "text_to_speech",
    "digest_collect",
    "scan_chunks",
    "knowledge_sql",
    "apple_calendar",
    "knowledge_search",
    "browser",
    "browser_axtree",
    "proactive_tools",
)

for _name in _BUILTIN_TOOL_MODULES:
    try:
        importlib.import_module(f"openjarvis.tools.{_name}")
    except ImportError as _exc:
        logger.debug("Optional tool %s not loaded: %s", _name, _exc)

try:
    import openjarvis.tools.gmail_move  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.gmail_draft  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.imap_draft  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.gmail_read  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.gdrive_tools  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.gcalendar_tools  # noqa: F401
except ImportError:
    pass

try:
    import openjarvis.tools.gcontacts_tools  # noqa: F401
except ImportError:
    pass

__all__ = ["BaseTool", "ToolExecutor", "ToolSpec"]
