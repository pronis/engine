"""Bidirectional JSON-RPC 2.0 over a subprocess's stdio, one message per line.

ACP differs from the MCP stdio transport in one way that matters: the agent
sends *requests* back to the client (``session/request_permission``) while
the client's own ``session/prompt`` is still outstanding. A dedicated reader
thread therefore routes responses to their waiting caller and hands agent
requests/notifications to the callbacks the owner registered.
"""

from __future__ import annotations

import itertools
import json
import logging
import subprocess
import threading
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class ACPError(Exception):
    """A JSON-RPC error: raised by handlers to answer one, raised to callers."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> Dict[str, Any]:
        err: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return err


RequestHandler = Callable[[str, Any], Any]
NotificationHandler = Callable[[str, Any], None]


class ACPConnection:
    """Spawn *command* and speak newline-delimited JSON-RPC with it."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        on_request: RequestHandler,
        on_notification: NotificationHandler,
    ) -> None:
        self._on_request = on_request
        self._on_notification = on_notification
        self._ids = itertools.count(1)
        self._pending: Dict[int, Dict[str, Any]] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._closed = threading.Event()
        self._process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            text=True,
            bufsize=1,
        )
        self._reader = threading.Thread(
            target=self._read_loop, name="openjarvis-acp-reader", daemon=True
        )
        self._reader.start()
        # An undrained stderr pipe fills and blocks the agent mid-answer.
        threading.Thread(
            target=self._drain_stderr, name="openjarvis-acp-stderr", daemon=True
        ).start()

    # -- outbound -----------------------------------------------------------

    def request(self, method: str, params: Any = None, *, timeout: float) -> Any:
        """Send a request and block for its result; ``ACPError`` on an error reply."""
        request_id = next(self._ids)
        slot: Dict[str, Any] = {"event": threading.Event()}
        with self._pending_lock:
            self._pending[request_id] = slot
        try:
            self._write({"jsonrpc": "2.0", "id": request_id, "method": method,
                         "params": params})
            if not slot["event"].wait(timeout):
                raise TimeoutError(f"ACP {method} (id {request_id}) timed out")
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)
        if "error" in slot:
            err = slot["error"] or {}
            raise ACPError(err.get("code", INTERNAL_ERROR),
                           err.get("message", "error"), err.get("data"))
        if "eof" in slot:
            raise RuntimeError(f"ACP agent exited before answering {method}")
        return slot.get("result")

    def notify(self, method: str, params: Any = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _write(self, message: Dict[str, Any]) -> None:
        proc = self._process
        if self._closed.is_set() or proc.stdin is None:
            raise RuntimeError("ACP connection is closed")
        line = json.dumps(message, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError) as exc:
                raise RuntimeError("ACP agent closed its stdin") from exc

    # -- inbound ------------------------------------------------------------

    def _read_loop(self) -> None:
        stdout = self._process.stdout
        try:
            for raw in stdout or ():
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("ACP agent wrote a non-JSON line: %.200s", line)
                    continue
                if isinstance(message, dict):
                    self._dispatch(message)
        finally:
            with self._pending_lock:
                waiting = list(self._pending.values())
                self._pending.clear()
            for slot in waiting:
                slot["eof"] = True
                slot["event"].set()

    def _dispatch(self, message: Dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:
            with self._pending_lock:
                slot = self._pending.get(message.get("id"))
            if slot is None:
                logger.debug("ACP reply for unknown id %r", message.get("id"))
                return
            if "error" in message:
                slot["error"] = message["error"]
            else:
                slot["result"] = message.get("result")
            slot["event"].set()
            return
        if "id" not in message:
            try:
                self._on_notification(method, message.get("params"))
            except Exception:
                logger.exception("ACP notification handler failed for %s", method)
            return
        # A handler may block (permission round-trip); the reader must not.
        threading.Thread(
            target=self._serve_request,
            args=(message["id"], method, message.get("params")),
            name=f"openjarvis-acp-{method}",
            daemon=True,
        ).start()

    def _serve_request(self, request_id: Any, method: str, params: Any) -> None:
        reply: Dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
        try:
            reply["result"] = self._on_request(method, params)
        except ACPError as exc:
            reply["error"] = exc.to_dict()
        except Exception as exc:
            logger.exception("ACP request handler failed for %s", method)
            reply["error"] = ACPError(INTERNAL_ERROR, str(exc)).to_dict()
        try:
            self._write(reply)
        except RuntimeError:
            pass  # agent already gone; nothing to answer

    def _drain_stderr(self) -> None:
        for line in self._process.stderr or ():
            text = line.rstrip("\n")
            if text:
                logger.debug("[acp agent stderr] %s", text)

    # -- lifecycle ----------------------------------------------------------

    @property
    def alive(self) -> bool:
        return not self._closed.is_set() and self._process.poll() is None

    def close(self, *, grace: float = 2.0) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        proc = self._process
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=grace)


__all__ = [
    "ACPConnection",
    "ACPError",
    "INTERNAL_ERROR",
    "INVALID_PARAMS",
    "INVALID_REQUEST",
    "METHOD_NOT_FOUND",
    "PARSE_ERROR",
]
