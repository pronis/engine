"""Agent Client Protocol (ACP) client — external agents behind the approval gate."""

from openjarvis.acp.client import (
    PROTOCOL_VERSION,
    ACPClient,
    PromptResult,
    to_acp_mcp_server,
)
from openjarvis.acp.connection import ACPConnection, ACPError
from openjarvis.acp.permissions import PermissionBridge, select_option

__all__ = [
    "PROTOCOL_VERSION",
    "ACPClient",
    "ACPConnection",
    "ACPError",
    "PermissionBridge",
    "PromptResult",
    "select_option",
    "to_acp_mcp_server",
]
