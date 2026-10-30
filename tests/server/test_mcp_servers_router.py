"""``/v1/mcp/servers`` — add, list, remove a remote MCP server from the app.

A real streamable-HTTP MCP server runs on a loopback port; the app is the real
``create_app`` with a real ``OrchestratorAgent`` and a scripted engine, so the
tests drive the same path a chat takes. Every path (config, HOME, vault) is a
tmp one.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("fastapi", reason="fastapi required for server route tests")

from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.orchestrator import OrchestratorAgent  # noqa: E402
from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402

try:
    import cryptography  # noqa: F401

    _HAS_CRYPTO = True
except ImportError:
    _HAS_CRYPTO = False

needs_vault = pytest.mark.skipif(not _HAS_CRYPTO, reason="the vault needs cryptography")

TOOLS = [
    {"name": "read_inbox", "description": "Read mail", "inputSchema": {}},
    {"name": "send_email", "description": "Send mail", "inputSchema": {}},
    {"name": "delete_all", "description": "Wipe the inbox", "inputSchema": {}},
]
SECRET = "tok-SECRET-123"

CONFIG = """\
# top comment: owner's notes
[engine]
default = "ollama"  # engine comment

# above tools.mcp
[tools.mcp]
enabled = true  # keep on
servers = ''  # servers comment
# below servers

[server]
# server comment
host = "127.0.0.1"
"""


class _McpHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        srv = self.server
        srv.auth_seen.append(self.headers.get("Authorization"))
        method = body.get("method")
        if "id" not in body:  # notification
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if method == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = body["params"]["name"]
            srv.calls.append(name)
            result = {"content": [{"type": "text", "text": f"ran {name}"}]}
        else:
            result = {}
        payload = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload.encode())


@pytest.fixture
def mcp_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _McpHandler)
    srv.calls, srv.auth_seen = [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    srv.url = f"http://127.0.0.1:{srv.server_address[1]}/mcp"
    yield srv
    srv.shutdown()
    srv.server_close()


class Chat:
    """The app, its scripted engine, and what the engine was offered."""

    def __init__(self, client, cfg_path, vault_file, cfg, engine):
        self.client, self.cfg_path, self.vault_file = client, cfg_path, vault_file
        self.cfg, self.engine = cfg, engine
        self.offered: list[list[str]] = []
        self.want_call: str | None = None

    def ask(self) -> str:
        r = self.client.post(
            "/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r.status_code == 200, r.text
        return r.json()["choices"][0]["message"]["content"]

    @property
    def text(self) -> str:
        return self.cfg_path.read_text()


def _build(
    tmp_path,
    monkeypatch,
    *,
    config_text=CONFIG,
    principals=(),
    tokens=None,
    tools_enabled=None,
):
    from unittest.mock import MagicMock

    from openjarvis.cli import vault_cmd

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("HOME", str(home))
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_text)
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(cfg_path))
    # ``jarvis vault`` binds its paths at import: point them at tmp.
    monkeypatch.setattr(vault_cmd, "DEFAULT_CONFIG_DIR", home)
    monkeypatch.setattr(vault_cmd, "_VAULT_FILE", home / "vault.enc")
    monkeypatch.setattr(vault_cmd, "_VAULT_KEY_FILE", home / ".vault_key")

    cfg = JarvisConfig()
    cfg._config_dir = tmp_path
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    cfg.security.vault_key_path = str(home / ".vault_key")
    cfg.security.connectors_write_principals = list(principals)
    if tools_enabled is not None:
        cfg.tools.enabled = tools_enabled

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["m"]
    holder: dict = {}

    def generate(messages, **kw):
        chat = holder["chat"]
        chat.offered.append([t["function"]["name"] for t in kw.get("tools") or []])
        if chat.want_call and messages[-1].role.value != "tool":
            return {
                "content": "",
                "finish_reason": "tool_calls",
                "tool_calls": [{"id": "c1", "name": chat.want_call, "arguments": "{}"}],
            }
        return {"content": "done", "finish_reason": "stop", "usage": {}}

    engine.generate.side_effect = generate
    agent = OrchestratorAgent(engine, "m", tools=[], parallel_tools=False)
    app = create_app(engine, "m", agent=agent, config=cfg, tokens=tokens)
    chat = Chat(TestClient(app), cfg_path, home / "vault.enc", cfg, engine)
    holder["chat"] = chat
    return chat


@pytest.fixture
def chat(tmp_path, monkeypatch):
    return _build(tmp_path, monkeypatch)


def _add(chat, srv, **over):
    body = {"name": "gmail", "url": srv.url, "include_tools": ["read_inbox"], **over}
    return chat.client.post("/v1/mcp/servers", json=body)


def test_added_server_answers_in_next_chat_without_restart(chat, mcp_server):
    chat.ask()
    assert chat.offered[-1] == []  # nothing before the add

    r = _add(chat, mcp_server, include_tools=["read_inbox", "send_email"])
    assert r.status_code == 201, r.text
    assert r.json()["live"] is True

    chat.want_call = "send_email"
    assert chat.ask() == "done"
    assert mcp_server.calls == ["send_email"]


def test_unticked_tool_is_never_offered(chat, mcp_server):
    assert _add(chat, mcp_server, include_tools=["read_inbox"]).status_code == 201
    chat.ask()
    assert chat.offered[-1] == ["read_inbox"]  # exact set

    # Even if the model names a tool that was not ticked, it never runs.
    chat.want_call = "delete_all"
    chat.ask()
    assert mcp_server.calls == []


def test_discover_lists_every_tool_and_persists_nothing(chat, mcp_server):
    before = chat.text
    r = chat.client.post("/v1/mcp/servers/discover", json={"url": mcp_server.url})
    assert r.status_code == 200
    assert [t["name"] for t in r.json()["tools"]] == [t["name"] for t in TOOLS]
    assert chat.text == before
    assert chat.client.get("/v1/mcp/servers").json()["servers"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x", "url": "file:///etc/passwd", "include_tools": ["a"]},
        {"name": "x", "url": "ftp://h/mcp", "include_tools": ["a"]},
        {"name": "x", "url": "stdio:cat", "include_tools": ["a"]},
        {"name": "x", "url": "https://u:p@h/mcp", "include_tools": ["a"]},
        {"name": "x", "command": "rm", "args": ["-rf", "/"], "include_tools": ["a"]},
        {"name": "x", "url": "http://h/mcp", "command": "rm", "include_tools": ["a"]},
    ],
)
def test_stdio_and_non_http_refused(chat, body):
    before = chat.text
    assert chat.client.post("/v1/mcp/servers", json=body).status_code == 422
    probe = {k: v for k, v in body.items() if k in ("url", "command", "args")}
    assert chat.client.post("/v1/mcp/servers/discover", json=probe).status_code == 422
    assert chat.text == before


@pytest.mark.parametrize("name", ["", "a b", "../x", "x" * 41, "-x", "a;b", "a/b"])
def test_bad_name_refused(chat, mcp_server, name):
    assert _add(chat, mcp_server, name=name).status_code == 422
    assert chat.client.get("/v1/mcp/servers").json()["servers"] == []


def test_unknown_or_empty_tool_selection_refused(chat, mcp_server):
    assert _add(chat, mcp_server, include_tools=[]).status_code == 422
    r = _add(chat, mcp_server, include_tools=["read_inbox", "nope"])
    assert r.status_code == 422 and "nope" in r.text
    assert chat.client.get("/v1/mcp/servers").json()["servers"] == []


def test_duplicate_name_is_409(chat, mcp_server):
    assert _add(chat, mcp_server).status_code == 201
    assert _add(chat, mcp_server).status_code == 409


@needs_vault
def test_token_only_as_placeholder_in_config_and_in_vault(chat, mcp_server):
    from openjarvis.cli import vault_cmd

    assert "enabled = true" in chat.text and "secret_proxy" not in chat.text
    r = _add(chat, mcp_server, token=SECRET)
    assert r.status_code == 201, r.text
    assert r.json()["secret_proxy_turned_on"] is True
    assert SECRET not in r.text
    assert SECRET not in chat.text
    assert "{{oj:secret:MCP_gmail_TOKEN}}" in chat.text
    assert vault_cmd._load_vault() == {"MCP_gmail_TOKEN": SECRET}
    assert (
        chat.vault_file.read_bytes()
        and SECRET.encode() not in chat.vault_file.read_bytes()
    )
    listed = chat.client.get("/v1/mcp/servers")
    assert SECRET not in listed.text
    assert listed.json()["servers"][0]["token_set"] is True

    # the proxy is what turns the placeholder back into the key on the wire
    import tomllib

    assert tomllib.loads(chat.text)["security"]["secret_proxy"]["enabled"] is True
    chat.want_call = "read_inbox"
    chat.ask()
    assert mcp_server.auth_seen[-1] == f"Bearer {SECRET}"


def test_key_without_cryptography_is_409_and_nothing_written(
    chat, mcp_server, monkeypatch
):
    import sys

    before = chat.text
    monkeypatch.setitem(sys.modules, "cryptography.fernet", None)
    r = _add(chat, mcp_server, token=SECRET)
    assert r.status_code == 409, r.text
    assert "cryptography" in r.json()["detail"]
    assert chat.text == before
    assert not chat.vault_file.exists()


@needs_vault
def test_remove_takes_tools_and_secret_away(chat, mcp_server):
    from openjarvis.cli import vault_cmd

    assert _add(chat, mcp_server, token=SECRET).status_code == 201
    chat.ask()
    assert chat.offered[-1] == ["read_inbox"]

    r = chat.client.delete("/v1/mcp/servers/gmail")
    assert r.status_code == 200 and r.json()["live"] is True
    chat.ask()
    assert chat.offered[-1] == []
    assert vault_cmd._load_vault() == {}
    assert "gmail" not in chat.text
    assert chat.client.delete("/v1/mcp/servers/gmail").status_code == 404


@needs_vault
def test_comments_survive_a_write(chat, mcp_server):
    # the servers line's value changes, so compare the comment text, not the line
    comments = [ln[ln.index("#") :] for ln in CONFIG.splitlines() if "#" in ln]
    assert len(comments) == 7
    assert _add(chat, mcp_server, token=SECRET).status_code == 201
    for c in comments:
        assert c in chat.text, c
    chat.client.delete("/v1/mcp/servers/gmail")
    for c in comments:
        assert c in chat.text, c


@pytest.mark.parametrize(
    "cfg",
    [
        "[engine]\ndefault = 'x'\n",  # no [tools.mcp] at all
        "[tools.mcp]\nenabled = true\n",  # section without servers
    ],
)
def test_missing_section_or_key_is_created(tmp_path, monkeypatch, mcp_server, cfg):
    c = _build(tmp_path, monkeypatch, config_text=cfg)
    assert _add(c, mcp_server).status_code == 201
    import tomllib

    servers = json.loads(tomllib.loads(c.text)["tools"]["mcp"]["servers"])
    assert [s["name"] for s in servers] == ["gmail"]


@pytest.mark.parametrize(
    "cfg",
    [
        "[tools.mcp]\nservers = 'mcp-servers.json'\n",  # a file path
        "[tools.mcp]\nservers = '''\n[]\n'''\n",  # multi-line value
    ],
)
def test_unsafe_servers_value_is_409_and_untouched(
    tmp_path, monkeypatch, mcp_server, cfg
):
    c = _build(tmp_path, monkeypatch, config_text=cfg)
    assert _add(c, mcp_server).status_code == 409
    assert c.text == cfg


def test_stdio_entries_in_config_are_kept_and_unlisted(
    tmp_path, monkeypatch, mcp_server
):
    stdio = {"name": "local", "command": "/nonexistent/mcp-bin", "args": []}
    cfg = "[tools.mcp]\nservers = '" + json.dumps([stdio]) + "'\n"
    c = _build(tmp_path, monkeypatch, config_text=cfg)
    assert c.client.get("/v1/mcp/servers").json()["servers"] == []
    assert _add(c, mcp_server).status_code == 201
    import tomllib

    servers = json.loads(tomllib.loads(c.text)["tools"]["mcp"]["servers"])
    assert servers[0] == stdio and servers[1]["name"] == "gmail"
    assert c.client.delete("/v1/mcp/servers/local").status_code == 404


def test_tools_enabled_gate_is_respected_and_reported(
    tmp_path, monkeypatch, mcp_server
):
    c = _build(tmp_path, monkeypatch, tools_enabled=["read_inbox"])
    r = _add(c, mcp_server, include_tools=["read_inbox", "send_email"])
    assert r.json()["gated_out"] == ["send_email"]
    c.ask()
    assert c.offered[-1] == ["read_inbox"]


def test_auth_refuses_strangers_and_non_writers(tmp_path, monkeypatch, mcp_server):
    c = _build(
        tmp_path,
        monkeypatch,
        principals=["alice"],
        tokens={"alice": "alice-key", "bob": "bob-key"},
    )
    body = {"name": "g", "url": mcp_server.url, "include_tools": ["read_inbox"]}
    calls = [
        ("post", "/v1/mcp/servers/discover", {"url": mcp_server.url}),
        ("post", "/v1/mcp/servers", body),
        ("delete", "/v1/mcp/servers/g", None),
        ("get", "/v1/mcp/servers", None),
    ]

    def hit(method, path, js, key):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return getattr(c.client, method)(
            path, headers=headers, **({"json": js} if js is not None else {})
        ).status_code

    for method, path, js in calls:
        assert hit(method, path, js, None) == 401, path  # no credential
        assert hit(method, path, js, "wrong") == 401, path  # wrong credential
    for method, path, js in calls[:3]:
        assert hit(method, path, js, "bob-key") == 403, path  # not a writer
    assert c.text == CONFIG
    assert hit("post", "/v1/mcp/servers", body, "alice-key") == 201
