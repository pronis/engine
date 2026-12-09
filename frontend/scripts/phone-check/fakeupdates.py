"""A door's /updates/ folder for android-update.mjs: serves DIR on 127.0.0.1:PORT with the CORS
header the real door sends, which the app's page (origin http://tauri.localhost) needs to read
android.json. Usage: fakeupdates.py PORT DIR (DIR holds updates/)."""
import functools
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()


if __name__ == "__main__":
    port, root = int(sys.argv[1]), sys.argv[2]
    ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=root)).serve_forever()
