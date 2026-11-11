"""A stand-in door for the phone checks: health, one model, and a chat that logs what it got.
A chat sent with `use_tool` (the Image chip) answers with the tool's events and a made picture."""
import json, struct, sys, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = sys.argv[2]
IMAGE = "0123456789abcdef0123456789abcdef.png"
def png(w=64, h=64):
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    rows = b"".join(b"\0" + bytes((40, 120, 200)) * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
class H(BaseHTTPRequestHandler):
    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "*")
    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.end_headers()
    def reply(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code); self.cors(); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path.endswith("/health"): return self.reply({"status": "ok"})
        if self.path.endswith("/v1/images/" + IMAGE):
            body = png(); self.send_response(200); self.cors(); self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); return self.wfile.write(body)
        if self.path.endswith("/v1/models"): return self.reply({"object": "list", "data": [{"id": "fake-model", "object": "model", "owned_by": "door"}]})
        self.reply({"detail": "no"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); raw = self.rfile.read(n)
        if not self.path.endswith("/v1/chat/completions"): return self.reply({"detail": "no"}, 404)
        with open(LOG, "a") as f: f.write(raw.decode() + "\n")
        self.send_response(200); self.cors(); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        if json.loads(raw).get("use_tool") == "image_generate":
            start = {"tool": "image_generate", "arguments": json.dumps({"prompt": "a cat"})}
            end = {"tool": "image_generate", "success": True, "result": "shown", "metadata": {"image": IMAGE}}
            self.wfile.write(f"event: tool_call_start\ndata: {json.dumps(start)}\n\nevent: tool_call_end\ndata: {json.dumps(end)}\n\n".encode())
        for part in ({"choices": [{"delta": {"content": "Got both."}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
            self.wfile.write(f"data: {json.dumps(part)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
    def log_message(self, *a): pass
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
