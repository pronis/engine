"""A stand-in door for the phone checks: health, one model, and a chat that logs what it got.
A chat sent with `use_tool` (the Image chip) answers with the tool's events and a made picture;
one asking for a "document" answers with document_write's events, and the route serves it.
For the assistant panel (assist.mjs) it writes down every recording as HEARD says (default "What is
on today?"; empty for no words), reads any text aloud as a WAV made by espeak-ng, answers a chat with
"today" in it slowly and at length, holds one with "send" in it until its approval is answered, and
logs each speech request as {"stt": bytes} or {"tts": text}. STT=off and TTS=off refuse those routes
as a box without that backend does."""
import json, os, struct, subprocess, sys, threading, time, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = sys.argv[2]
HEARD = os.environ.get("HEARD", "What is on today?")
TODAY = ("You have two things today. At ten you meet the design team about the new phone panel, and at four "
         "you pick up the bike from the repair shop.\n\n- **10:00** Design team, second floor\n- **16:00** Bike repair, "
         "closes at 18:00\n\nRain is likely after three, so take a jacket.")
ASKED = {}  # approval id -> set once answered
def log(entry):
    with open(LOG, "a") as f: f.write(json.dumps(entry) + "\n")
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
        if self.path.endswith("/v1/approvals/pending"):
            return self.reply({"actions": [{"id": i, "action_type": "send_mail", "agent": "guest", "payload": {"tool": "send_mail", "arguments": {"to": "the landlord", "subject": "Heating"}}, "description": "Send a mail to the landlord about the heating"} for i, e in ASKED.items() if not e.is_set()]})
        self.reply({"detail": "no"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); raw = self.rfile.read(n)
        if self.path.endswith("/v1/speech/transcribe"):
            log({"stt": n})
            if os.environ.get("STT") == "off": return self.reply({"detail": "Speech backend not configured"}, 501)
            time.sleep(0.6)
            return self.reply({"text": HEARD, "language": "en", "confidence": 0.9, "duration_seconds": 2.0})
        if self.path.endswith("/v1/speech/synthesize"):
            log({"tts": json.loads(raw)["text"]})
            if os.environ.get("TTS") == "off": return self.reply({"detail": "No text-to-speech backend available"}, 503)
            body = subprocess.run(["espeak-ng", "--stdout", json.loads(raw)["text"]], capture_output=True, check=True).stdout
            self.send_response(200); self.cors(); self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); return self.wfile.write(body)
        if "/v1/approvals/" in self.path:
            _, which, verb = self.path.rsplit("/", 2)
            log({verb: which}); ASKED[which].set(); return self.reply({"status": verb})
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
        asked = str(json.loads(raw)["messages"][-1]["content"])
        if "today" in asked or "send" in asked:
            ask = "send" in asked
            tool = "send_mail" if ask else "calendar_list"
            self.wfile.write(f"event: tool_call_start\ndata: {json.dumps({'tool': tool, 'arguments': '{}'})}\n\n".encode())
            if ask:
                which = f"s{len(ASKED) + 1}"; ASKED[which] = threading.Event(); ASKED[which].wait(60)
            else: time.sleep(1.5)
            self.wfile.write(f"event: tool_call_end\ndata: {json.dumps({'tool': tool, 'success': True, 'result': 'ok'})}\n\n".encode())
            for word in ("The mail is on its way." if ask else TODAY).split(" "):
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': word + ' '}}]})}\n\n".encode()); self.wfile.flush()
                time.sleep(0.04)
            return self.wfile.write(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
        for part in ({"choices": [{"delta": {"content": "Got both."}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
            self.wfile.write(f"data: {json.dumps(part)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
    def log_message(self, *a): pass
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
