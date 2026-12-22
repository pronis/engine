"""scripts/verify-website.sh against a local server and a throwaway engine repo.

The real build (npm ci + vite) is replaced by a fake `npm` on PATH that writes a fixed
site into --outDir, so the test needs no network and runs in seconds. What it proves:
file names with spaces, brackets, `#`, `%`, quotes and backslashes are fetched, a cookie
with a quote reaches the server, the cookie never appears in any process's arguments
(the server scans /proc while it answers), a cookie with a line break is refused, a file
name with a newline is one DIFFERENT entry, a tampered file is DIFFERENT.
"""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify-website.sh"
FILES = {
    "index.html": "<html>site</html>",
    "assets/app.js": "console.log(1)",
    "assets/a file [1] #x.txt": "odd name",
    'assets/q"uote.txt': "quote",
    "assets/back\\slash.txt": "backslash",
    "assets/100%.txt": "percent",
    "assets/x%41y.txt": "looks encoded",
}
COOKIE = 'a="b"; c=d\\e'

FAKE_NPM = r"""#!/bin/sh
case "$1" in
  --version) echo 11.20.0 ;;
  ci) ;;
  run)
    env | grep -E '^(TAURI_ENV_PLATFORM|NODE_ENV)=' > "$HOME/seen-mode" || true
    while [ $# -gt 0 ]; do [ "$1" = --outDir ] && out="$2"; shift; done
    mkdir -p "$out/assets"
    printf '%s' '<html>site</html>' > "$out/index.html"
    printf '%s' 'console.log(1)' > "$out/assets/app.js"
    printf '%s' 'odd name' > "$out/assets/a file [1] #x.txt"
    printf '%s' 'quote' > "$out/assets/q\"uote.txt"
    printf '%s' 'backslash' > "$out/assets/back\\slash.txt"
    printf '%s' 'percent' > "$out/assets/100%.txt"
    printf '%s' 'looks encoded' > "$out/assets/x%41y.txt"
    EXTRA
    ;;
esac
"""
NEWLINE_NAME = r"""printf '%s' 'nl' > "$out/assets/line1
line2.txt"
"""


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


@pytest.fixture
def engine(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "engine"
    (repo / "frontend").mkdir(parents=True)
    (repo / "frontend" / "package.json").write_text("{}")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "x")
    return repo, _git(repo, "rev-parse", "HEAD")


def _argv_with(needle: bytes) -> bool:
    """True when any process's command line holds needle."""
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if needle in (entry / "cmdline").read_bytes():
                    return True
            except OSError:
                pass
    return False


def _serve(files: dict[str, str], commit: str, need_cookie: bool):
    seen_paths: list[str] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen_paths.append(self.path)
            if _argv_with(COOKIE.encode()):
                seen_paths.append("COOKIE-IN-ARGV")
            if need_cookie and self.headers.get("Cookie") != COOKIE:
                self.send_response(302)
                self.end_headers()
                return
            from urllib.parse import unquote

            path = unquote(self.path.lstrip("/"))
            body = (
                json.dumps({"engine_commit": commit, "dirty": False})
                if path == "build.json"
                else files.get(path)
            )
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen_paths


def _run(
    tmp_path: Path,
    repo: Path,
    srv,
    cookie: str | None = None,
    extra: str = "",
    env_extra: dict | None = None,
):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    npm = bindir / "npm"
    npm.write_text(FAKE_NPM.replace("EXTRA", extra))
    npm.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "PRONIS_ENGINE_REPO": str(repo),
        "HOME": str(tmp_path),
        **(env_extra or {}),
    }
    env.pop("PRONIS_SITE_COOKIE", None)
    if cookie is not None:
        env["PRONIS_SITE_COOKIE"] = cookie
    return subprocess.run(
        ["bash", str(SCRIPT), f"http://127.0.0.1:{srv.server_address[1]}"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


def test_match_with_odd_names_and_cookie(tmp_path, engine):
    repo, commit = engine
    srv, paths = _serve(FILES, commit, need_cookie=True)
    try:
        r = _run(tmp_path, repo, srv, cookie=COOKIE)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "7 files of the rebuild compared, 0 differ" in r.stdout
    assert r.stdout.strip().endswith("MATCH")
    assert "/assets/a%20file%20%5B1%5D%20%23x.txt" in paths
    assert "/assets/q%22uote.txt" in paths and "/assets/back%5Cslash.txt" in paths
    assert "/assets/100%25.txt" in paths and "/assets/x%2541y.txt" in paths
    assert "COOKIE-IN-ARGV" not in paths, "the cookie showed in a process's arguments"


def test_a_file_name_with_a_newline_is_one_different_entry(tmp_path, engine):
    repo, commit = engine
    srv, _ = _serve(FILES, commit, need_cookie=False)
    try:
        r = _run(tmp_path, repo, srv, extra=NEWLINE_NAME)
    finally:
        srv.shutdown()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "8 files of the rebuild compared, 1 differ" in r.stdout
    different = [x for x in r.stdout.splitlines() if x.startswith("DIFFERENT  /")]
    assert different == [
        "DIFFERENT  /assets/line1\\nline2.txt"
        "  (the file name contains a newline, which a URL cannot carry)"
    ]


@pytest.mark.parametrize("cookie", ["a=b\nHeader: injected", "a=b\r\nHeader: injected"])
def test_a_cookie_with_a_line_break_is_refused_before_any_request(
    tmp_path, engine, cookie
):
    repo, commit = engine
    srv, paths = _serve(FILES, commit, need_cookie=False)
    try:
        r = _run(tmp_path, repo, srv, cookie=cookie)
    finally:
        srv.shutdown()
    assert r.returncode == 2 and "line break" in r.stderr, r.stdout + r.stderr
    assert paths == [], "nothing was sent"


def test_tampered_file_is_different(tmp_path, engine):
    repo, commit = engine
    srv, _ = _serve({**FILES, "assets/app.js": "evil()"}, commit, need_cookie=False)
    try:
        r = _run(tmp_path, repo, srv)
    finally:
        srv.shutdown()
    assert r.returncode == 1
    assert "DIFFERENT  /assets/app.js" in r.stdout
    assert r.stdout.strip().endswith("DIFFERENT")


def test_missing_cookie_is_reported(tmp_path, engine):
    repo, commit = engine
    srv, _ = _serve(FILES, commit, need_cookie=True)
    try:
        r = _run(tmp_path, repo, srv)
    finally:
        srv.shutdown()
    assert r.returncode == 2
    assert "HTTP 302" in r.stderr


def test_cookie_not_in_script_source_command_lines():
    src = SCRIPT.read_text()
    assert '-H "Cookie' not in src
    assert "curl" in src and "-K -" in src


def test_the_rebuild_runs_without_the_build_modes_the_site_build_drops(
    tmp_path, engine
):
    repo, commit = engine
    srv, _ = _serve(FILES, commit, need_cookie=False)
    try:
        r = _run(
            tmp_path,
            repo,
            srv,
            env_extra={"TAURI_ENV_PLATFORM": "linux", "NODE_ENV": "development"},
        )
    finally:
        srv.shutdown()
    assert r.stdout.strip().endswith("MATCH"), r.stdout + r.stderr
    assert (tmp_path / "seen-mode").read_text() == ""
