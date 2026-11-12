"""A stand-in model for the desktop app's own engine: an OpenAI-compatible chat endpoint
that answers a request offering `document_write` with one call to it, and any later
turn (the tool's result is in the messages) with a short reply. Lets the real engine run
the real tool, card and save dialog with no model and no door.
Usage: python3 fakemodel.py <port>"""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKDOWN = "# Lettre à Marie\n\n**Madame**, merci pour tout.\n\n| Jour | Heure |\n|---|---|\n| Lundi | 9 h |\n"
CALL = {"id": "call_doc", "type": "function",
        "function": {"name": "document_write", "arguments": json.dumps({"title": "Lettre à Marie", "markdown": MARKDOWN})}}


class H(BaseHTTPRequestHandler):
    def reply(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            return self.reply({"object": "list", "data": [{"id": "fake-model", "object": "model", "owned_by": "fake"}]})
        if self.path.endswith("/health"):
            return self.reply({"status": "ok"})
        self.reply({"detail": "no"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        print(self.path, [m.get("role") for m in req.get("messages", [])], flush=True)
        offered = any(t.get("function", {}).get("name") == "document_write" for t in req.get("tools") or [])
        done = any(m.get("role") == "tool" for m in req.get("messages", []))
        message = ({"role": "assistant", "content": "", "tool_calls": [CALL]} if offered and not done
                   else {"role": "assistant", "content": "The letter is ready to save."})
        finish = "tool_calls" if message.get("tool_calls") else "stop"
        if req.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            delta = dict(message)
            if "tool_calls" in delta:
                delta["tool_calls"] = [{**CALL, "index": 0}]
            for chunk in ({"choices": [{"index": 0, "delta": delta}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}):
                self.wfile.write(f"data: {json.dumps({'id': 'x', 'object': 'chat.completion.chunk', 'created': int(time.time()), 'model': 'fake-model', **chunk})}\n\n".encode())
            return self.wfile.write(b"data: [DONE]\n\n")
        self.reply({"id": "x", "object": "chat.completion", "created": int(time.time()), "model": "fake-model",
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
