"""ACP client: drive an external Agent Client Protocol agent over stdio.

Built against ``@agentclientprotocol/sdk`` schema.json 0.14.1
(``PROTOCOL_VERSION = 1``). Only the client-side methods the core needs are
implemented: ``initialize``, ``session/new``, ``session/prompt``,
``session/cancel``; inbound ``session/update`` is published on the event
bus and ``session/request_permission`` is answered by ``PermissionBridge``.
The client advertises no fs/terminal capability, so any such request is
answered ``-32601`` per spec.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

import openjarvis
from openjarvis.acp.connection import METHOD_NOT_FOUND, ACPConnection, ACPError
from openjarvis.acp.permissions import DEFAULT_TIMEOUT_SECONDS, PermissionBridge
from openjarvis.acp.policy import ACPPermissionPolicy
from openjarvis.core.events import EventBus, EventType, get_event_bus
from openjarvis.tools.approval_store import ApprovalStore

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
SOURCE = "acp"

_FINAL_STATUSES = ("completed", "failed")


def to_acp_mcp_server(server: Mapping[str, Any]) -> Dict[str, Any]:
    """Core MCP server config (``tools.mcp.servers`` entry) → ACP ``McpServer``."""
    name = str(server.get("name") or server.get("command") or server.get("url"))
    url = server.get("url")
    if url:
        headers = [{"name": k, "value": str(v)}
                   for k, v in dict(server.get("headers") or {}).items()]
        token = server.get("token")
        if token and not any(h["name"].lower() == "authorization" for h in headers):
            headers.append({"name": "Authorization", "value": f"Bearer {token}"})
        kind = "sse" if server.get("transport") == "sse" else "http"
        return {"type": kind, "name": name, "url": url, "headers": headers}
    env = server.get("env") or {}
    return {
        "name": name,
        "command": str(server.get("command", "")),
        "args": [str(a) for a in server.get("args") or []],
        "env": [{"name": k, "value": str(v)} for k, v in dict(env).items()],
    }


@dataclass
class PromptResult:
    stop_reason: str
    text: str = ""
    usage: Optional[Dict[str, Any]] = None
    raw: Dict[str, Any] = field(default_factory=dict)


class ACPClient:
    """One agent subprocess; sessions are created on it with ``new_session``."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        bus: Optional[EventBus] = None,
        approval_store: Optional[ApprovalStore] = None,
        permission_timeout: float = DEFAULT_TIMEOUT_SECONDS,
        permission_policy: Optional[ACPPermissionPolicy] = None,
        request_timeout: float = 600.0,
        client_name: str = "openjarvis",
    ) -> None:
        self._bus = bus if bus is not None else get_event_bus()
        self._request_timeout = request_timeout
        self._client_name = client_name
        self._permissions = PermissionBridge(
            approval_store if approval_store is not None else _default_store(),
            timeout=permission_timeout,
            policy=permission_policy,
        )
        self.agent_capabilities: Dict[str, Any] = {}
        self.agent_info: Dict[str, Any] = {}
        self._buffers: Dict[str, List[str]] = {}
        self._cancelled: Dict[str, threading.Event] = {}
        self._tool_titles: Dict[str, str] = {}
        self._conn = ACPConnection(
            command, cwd=cwd, env=env,
            on_request=self._handle_request,
            on_notification=self._handle_notification,
        )

    # -- client → agent -----------------------------------------------------

    def initialize(self) -> Dict[str, Any]:
        result = self._conn.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {
                    "name": self._client_name,
                    "version": str(openjarvis.__version__),
                },
            },
            timeout=self._request_timeout,
        ) or {}
        version = result.get("protocolVersion")
        if version != PROTOCOL_VERSION:
            self.close()
            raise ACPError(
                METHOD_NOT_FOUND,
                f"ACP agent speaks protocol {version!r}, client speaks "
                f"{PROTOCOL_VERSION}",
            )
        self.agent_capabilities = result.get("agentCapabilities") or {}
        self.agent_info = result.get("agentInfo") or {}
        return result

    def new_session(
        self, cwd: str, mcp_servers: Iterable[Mapping[str, Any]] = ()
    ) -> str:
        """``session/new`` carrying the core's MCP servers the agent can take."""
        supported = self.agent_capabilities.get("mcpCapabilities") or {}
        servers: List[Dict[str, Any]] = []
        for server in mcp_servers:
            acp = to_acp_mcp_server(server)
            kind = acp.get("type")
            if kind in ("http", "sse") and not supported.get(kind):
                logger.warning(
                    "ACP agent lacks %s MCP support; dropping server %r",
                    kind, acp["name"],
                )
                continue
            servers.append(acp)
        result = self._conn.request(
            "session/new", {"cwd": str(cwd), "mcpServers": servers},
            timeout=self._request_timeout,
        ) or {}
        session_id = str(result["sessionId"])
        self._cancelled[session_id] = threading.Event()
        return session_id

    def prompt(
        self, session_id: str, content: Union[str, Sequence[Mapping[str, Any]]]
    ) -> PromptResult:
        blocks = [{"type": "text", "text": content}] if isinstance(
            content, str) else [dict(b) for b in content]
        self._buffers[session_id] = []
        self._cancelled.setdefault(session_id, threading.Event()).clear()
        self._publish(EventType.AGENT_TURN_START, {"session_id": session_id})
        try:
            result = self._conn.request(
                "session/prompt", {"sessionId": session_id, "prompt": blocks},
                timeout=self._request_timeout,
            ) or {}
        except BaseException as exc:
            self._publish(EventType.AGENT_TURN_END,
                          {"session_id": session_id, "error": str(exc)})
            raise
        text = "".join(self._buffers.pop(session_id, []))
        stop = str(result.get("stopReason", "end_turn"))
        self._publish(EventType.AGENT_TURN_END,
                      {"session_id": session_id, "stop_reason": stop})
        return PromptResult(stop_reason=stop, text=text,
                            usage=result.get("usage"), raw=result)

    def cancel(self, session_id: str) -> None:
        self._cancelled.setdefault(session_id, threading.Event()).set()
        self._conn.notify("session/cancel", {"sessionId": session_id})

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "ACPClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # -- agent → client -----------------------------------------------------

    def _handle_request(self, method: str, params: Any) -> Any:
        if method == "session/request_permission":
            params = params or {}
            return self._permissions.decide(
                params, cancelled=self._cancelled.get(str(params.get("sessionId")))
            )
        raise ACPError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _handle_notification(self, method: str, params: Any) -> None:
        if method != "session/update" or not isinstance(params, dict):
            return
        session_id = str(params.get("sessionId", ""))
        update = params.get("update") or {}
        kind = update.get("sessionUpdate", "")
        base = {"source": SOURCE, "session_id": session_id, "kind": kind}

        if kind.endswith("_chunk"):
            content = update.get("content") or {}
            text = content.get("text") if content.get("type") == "text" else None
            if kind == "agent_message_chunk" and text and session_id in self._buffers:
                self._buffers[session_id].append(text)
            self._publish(EventType.TRACE_STEP,
                          {**base, "text": text, "content": content})
        elif kind == "tool_call":
            call_id = str(update.get("toolCallId", ""))
            title = update.get("title") or call_id
            self._tool_titles[call_id] = title
            self._publish(EventType.TOOL_CALL_START, {
                **base, "tool": title, "tool_call_id": call_id,
                "tool_kind": update.get("kind"), "status": update.get("status"),
                "arguments": update.get("rawInput"),
            })
        elif kind == "tool_call_update":
            call_id = str(update.get("toolCallId", ""))
            status = update.get("status")
            data = {
                **base, "tool": self._tool_titles.get(call_id, call_id),
                "tool_call_id": call_id, "status": status,
                "result": update.get("rawOutput"), "content": update.get("content"),
            }
            if status in _FINAL_STATUSES:
                self._tool_titles.pop(call_id, None)
                self._publish(EventType.TOOL_CALL_END,
                              {**data, "success": status == "completed"})
            else:
                self._publish(EventType.TRACE_STEP, data)
        else:
            self._publish(EventType.TRACE_STEP, {**base, "update": update})

    def _publish(self, event_type: EventType, data: Dict[str, Any]) -> None:
        try:
            self._bus.publish(event_type, data)
        except Exception:
            logger.exception("ACP event %s dropped by a subscriber", event_type)


def _default_store() -> ApprovalStore:
    from openjarvis.tools import proactive_tools

    return proactive_tools.get_store()


__all__ = ["PROTOCOL_VERSION", "ACPClient", "PromptResult", "to_acp_mcp_server"]
