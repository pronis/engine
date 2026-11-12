"""A stand-in door for the phone checks: health, one model, and a chat that logs what it got.
A chat sent with `use_tool` (the Image chip) answers with the tool's events and a made picture;
one asking for a "document" answers with document_write's events, and the route serves it."""
import json, struct, sys, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = sys.argv[2]
IMAGE = "0123456789abcdef0123456789abcdef.png"
DOCUMENT = "fedcba9876543210fedcba9876543210"
# Stand-ins with each format's real type: the check is the card and the save, not the renderer.
DOCUMENT_BODIES = {
    "md": ("text/markdown; charset=utf-8", "# Lettre à Marie\n\n**Madame**, merci pour tout.\n\n| Jour | Heure |\n|---|---|\n| Lundi | 9 h |\n".encode()),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04 stand-in"),
    "pdf": ("application/pdf", b"%PDF-1.4 stand-in"),
}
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
        if f"/v1/documents/{DOCUMENT}?format=" in self.path:
            kind, body = DOCUMENT_BODIES.get(self.path.rsplit("=", 1)[1], (None, None))
            if kind is None: return self.reply({"detail": "format"}, 400)
            self.send_response(200); self.cors(); self.send_header("Content-Type", kind)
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
        elif "document" in raw.decode():
            start = {"tool": "document_write", "arguments": json.dumps({"title": "Lettre à Marie"})}
            end = {"tool": "document_write", "success": True, "result": "shown", "metadata": {"document": DOCUMENT, "title": "Lettre à Marie"}}
            self.wfile.write(f"event: tool_call_start\ndata: {json.dumps(start)}\n\nevent: tool_call_end\ndata: {json.dumps(end)}\n\n".encode())
        for part in ({"choices": [{"delta": {"content": "Got both."}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
            self.wfile.write(f"data: {json.dumps(part)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
    def log_message(self, *a): pass
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
