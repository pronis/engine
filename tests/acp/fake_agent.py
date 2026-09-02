"""A minimal ACP agent over stdio, driven by the prompt text it receives.

``hello``  → two agent_message_chunks, end_turn.
``tool``   → tool_call, session/request_permission, then a tool_call_update
             and a chunk echoing the chosen optionId (or ``cancelled``).
``rm``     → the same, with a ``delete``-kind tool call.
``fs``     → asks the client for fs/read_text_file and echoes the error code.
Anything else → refusal.
"""

from __future__ import annotations

import json
import sys

_next_id = 100


def _write(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _read() -> dict | None:
    line = sys.stdin.readline()
    if not line:
        return None
    return json.loads(line)


def _reply(request_id, result: dict) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "result": result})


def _update(session_id: str, update: dict) -> None:
    _write({"jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": session_id, "update": update}})


def _chunk(session_id: str, text: str) -> None:
    _update(session_id, {"sessionUpdate": "agent_message_chunk",
                         "content": {"type": "text", "text": text}})


def _ask(method: str, params: dict) -> dict:
    """Send a request to the client and block for its reply."""
    global _next_id
    _next_id += 1
    request_id = _next_id
    _write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    while True:
        msg = _read()
        if msg is None:
            sys.exit(0)
        if msg.get("id") == request_id and "method" not in msg:
            return msg
        if msg.get("method") == "session/cancel":
            continue  # the pending permission answers with "cancelled"


def _prompt(request_id, params: dict) -> None:
    session_id = params["sessionId"]
    text = "".join(b.get("text", "") for b in params["prompt"])
    if text == "hello":
        _chunk(session_id, "Hello ")
        _update(session_id, {"sessionUpdate": "agent_thought_chunk",
                             "content": {"type": "text", "text": "thinking"}})
        _chunk(session_id, "world")
        _reply(request_id, {"stopReason": "end_turn"})
        return
    if text in ("tool", "rm"):
        kind = "execute" if text == "tool" else "delete"
        title = "Run `ls`" if text == "tool" else "Delete build/"
        raw = {"command": "ls"} if text == "tool" else {"path": "build/"}
        _update(session_id, {
            "sessionUpdate": "tool_call", "toolCallId": "call-1",
            "title": title, "kind": kind, "status": "pending",
            "rawInput": raw,
        })
        answer = _ask("session/request_permission", {
            "sessionId": session_id,
            "toolCall": {"toolCallId": "call-1", "title": title,
                         "kind": kind, "rawInput": raw},
            "options": [
                {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                {"optionId": "always", "name": "Always", "kind": "allow_always"},
                {"optionId": "reject", "name": "Reject", "kind": "reject_once"},
            ],
        })
        outcome = answer.get("result", {}).get("outcome", {})
        if outcome.get("outcome") == "cancelled":
            _reply(request_id, {"stopReason": "cancelled"})
            return
        chosen = outcome.get("optionId")
        ok = chosen in ("allow", "always")
        _update(session_id, {
            "sessionUpdate": "tool_call_update", "toolCallId": "call-1",
            "status": "completed" if ok else "failed",
            "rawOutput": {"stdout": "a b c"} if ok else None,
        })
        _chunk(session_id, f"{'ran' if ok else 'refused'}:{chosen}")
        _reply(request_id, {"stopReason": "end_turn"})
        return
    if text == "fs":
        answer = _ask("fs/read_text_file",
                      {"sessionId": session_id, "path": "/etc/hostname"})
        code = answer.get("error", {}).get("code")
        _chunk(session_id, f"fs:{code}")
        _reply(request_id, {"stopReason": "end_turn"})
        return
    _reply(request_id, {"stopReason": "refusal"})


def main() -> None:
    while True:
        msg = _read()
        if msg is None:
            return
        method = msg.get("method")
        request_id = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            _reply(request_id, {
                "protocolVersion": params.get("protocolVersion"),
                "agentCapabilities": {"loadSession": False,
                                      "mcpCapabilities": {"http": True, "sse": False}},
                "agentInfo": {"name": "fake-acp-agent", "version": "0.0.1"},
                "authMethods": [],
            })
        elif method == "session/new":
            _reply(request_id, {"sessionId": "sess-1",
                                "_meta": {"cwd": params.get("cwd"),
                                          "mcpServers": params.get("mcpServers")}})
        elif method == "session/prompt":
            _prompt(request_id, params)
        elif request_id is not None:
            _write({"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": f"unknown {method}"}})


if __name__ == "__main__":
    main()
