"""``/v1/mcp/servers`` — add, list and remove remote MCP servers from the app.

The only other way to connect a service is to hand-edit ``[tools.mcp] servers``
in ``config.toml``. These routes do that edit for a person who will not:

* **discover** connects to a URL and lists the tools it offers (persists nothing);
* **add** re-discovers server-side, stores any token in the ``jarvis vault`` and
  writes only its ``{{oj:secret:NAME}}`` placeholder to the config;
* **remove** takes the server out of the config and its token out of the vault.

After an add or a remove the running server swaps its MCP tools in place
(:func:`reload_mcp_tools`), so the next chat sees the change without a restart.
Remote (http/https) servers only: a stdio server is a program run on this
machine and stays a hand-edit.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.config import get_config_path
from openjarvis.server.connectors_router import _require_writer

try:
    from fastapi import APIRouter, Depends, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:
    raise ImportError("fastapi is required for MCP server routes")

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/mcp/servers", tags=["mcp"])

# The name becomes a vault key and a config value, so it is an identifier.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
# One writer at a time: the config edit, the vault write and the tool swap
# are a unit.
_WRITE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class _DiscoverBody(BaseModel):
    # ``forbid``: a stdio shape (``command`` / ``args``) is a 422, not ignored.
    model_config = ConfigDict(extra="forbid")

    url: str
    token: Optional[str] = None


class _AddBody(_DiscoverBody):
    name: str
    include_tools: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _clean_url(url: str) -> str:
    from urllib.parse import urlparse

    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(422, "The address must start with http:// or https://")
    if parsed.username or parsed.password:
        raise HTTPException(
            422, "Do not put a password in the address; use the access-key box"
        )
    return url


def _clean_token(token: Optional[str]) -> Optional[str]:
    token = (token or "").strip()
    if not token:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token):
        raise HTTPException(422, "The access key must not contain spaces or breaks")
    return token


def _clean_name(name: str) -> str:
    if not _NAME.match(name):
        raise HTTPException(
            422,
            "The name must be 1-40 letters, digits, '-' or '_', "
            "starting with a letter or digit",
        )
    return name


def _vault_key(name: str) -> str:
    return f"MCP_{name}_TOKEN"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _discover(url: str, token: Optional[str]) -> List[Dict[str, str]]:
    """Connect over streamable HTTP and list the server's tools."""
    from openjarvis.mcp.client import MCPClient
    from openjarvis.mcp.transport import StreamableHTTPTransport

    client = MCPClient(
        StreamableHTTPTransport(
            url, token=token, connect_timeout=8.0, request_timeout=20.0
        )
    )
    try:
        client.initialize()
        specs = client.list_tools()
    except Exception as exc:  # noqa: BLE001 - shown to the person as text
        # Transport errors name scheme://host only, never the path or token.
        raise HTTPException(
            502, f"Could not read the tools from that service: {exc}"
        ) from exc
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            logger.debug("MCP discovery client close failed", exc_info=True)
    return [{"name": s.name, "description": s.description} for s in specs]


# ---------------------------------------------------------------------------
# Config file
# ---------------------------------------------------------------------------


def _config_path() -> Path:
    """The file ``load_config`` read, resolved the way it resolves it."""
    named = os.environ.get("OPENJARVIS_CONFIG")
    return Path(named).expanduser().resolve() if named else get_config_path()


def _toml_string(value: str) -> str:
    if "'" not in value and not any(ord(c) < 32 for c in value):
        return f"'{value}'"  # literal: stays readable for a hand editor
    return json.dumps(value, ensure_ascii=False)


def _set_key(text: str, section: str, key: str, rendered: str) -> str:
    """Set ``key = rendered`` inside ``[section]``, line-level.

    Every comment survives. A one-line string value is replaced (its trailing
    comment kept); a missing key is added after the section's last setting; a
    missing section is appended. A multi-line value raises ``ValueError``.
    """
    head = re.compile(rf"^\[{re.escape(section)}\][ \t]*(#.*)?\n", re.MULTILINE)
    match = head.search(text)
    if match is None:
        sep = "" if text.endswith("\n") or not text else "\n"
        return f"{text}{sep}\n[{section}]\n{key} = {rendered}\n"
    end = re.compile(r"^\[", re.MULTILINE).search(text, match.end())
    stop = end.start() if end else len(text)
    body = text[match.end() : stop]
    line = re.compile(
        rf"^{re.escape(key)}[ \t]*=[ \t]*"
        r"(?:'[^'\n]*'|\"(?:[^\"\\\n]|\\.)*\"|[^\s#'\"][^#\n]*)?"
        r"(?P<rest>[ \t]*(?:#.*)?)$",
        re.MULTILINE,
    )
    found = line.search(body)
    if found is not None:
        raw = body[found.start() : found.end()]
        if "'''" in raw or '"""' in raw:
            raise ValueError(f"{key} in [{section}] is a multi-line value")
        new_line = f"{key} = {rendered}{found.group('rest')}"
        body = body[: found.start()] + new_line + body[found.end() :]
    elif re.search(rf"^{re.escape(key)}[ \t]*=", body, re.MULTILINE):
        raise ValueError(f"{key} in [{section}] is not a one-line value")
    else:
        lines = body.splitlines(keepends=True)
        last = max(
            (
                i
                for i, ln in enumerate(lines)
                if ln.strip() and not ln.lstrip().startswith("#")
            ),
            default=-1,
        )
        if last >= 0 and not lines[last].endswith("\n"):
            lines[last] += "\n"
        lines.insert(last + 1, f"{key} = {rendered}\n")
        body = "".join(lines)
    return text[: match.end()] + body + text[stop:]


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _write_config(
    path: Path, servers: List[Any], *, enable_secret_proxy: bool = False
) -> str:
    """Rewrite ``servers`` (and optionally the secret-proxy flag) in place.

    Returns the previous text. The new text is re-parsed and must equal the old
    document with exactly these keys changed, or nothing is written.
    """
    try:
        old = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        old = ""
    try:
        before = tomllib.loads(old)
        new = _set_key(
            old,
            "tools.mcp",
            "servers",
            _toml_string(
                json.dumps(servers, separators=(",", ":"), ensure_ascii=False)
            ),
        )
        expected = copy.deepcopy(before)
        expected.setdefault("tools", {}).setdefault("mcp", {})["servers"] = json.dumps(
            servers, separators=(",", ":"), ensure_ascii=False
        )
        if enable_secret_proxy:
            new = _set_key(new, "security.secret_proxy", "enabled", "true")
            sec = expected.setdefault("security", {}).setdefault("secret_proxy", {})
            sec["enabled"] = True
        if tomllib.loads(new) != expected:
            raise ValueError("the rewritten file does not read back as expected")
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        raise HTTPException(
            409, f"The settings file could not be changed safely: {exc}"
        ) from exc
    _write_atomic(path, new)
    return old


def _read_servers(path: Path) -> List[Any]:
    """The inline-JSON server list in the config file ([] when none is set)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except tomllib.TOMLDecodeError as exc:
        raise HTTPException(409, f"The settings file is not valid: {exc}") from exc
    raw = (((data.get("tools") or {}).get("mcp")) or {}).get("servers", "")
    if not isinstance(raw, str):
        raise HTTPException(409, "The server list is not a text value")
    if not raw.strip():
        return []
    if not raw.lstrip().startswith(("[", "{")):
        raise HTTPException(
            409,
            "The server list lives in a separate file "
            f"({raw.strip()}); edit that file by hand",
        )
    try:
        servers = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(409, f"The server list is not valid: {exc}") from exc
    return [servers] if isinstance(servers, dict) else list(servers)


def _is_remote(entry: Any) -> bool:
    return isinstance(entry, dict) and bool(entry.get("url"))


# ---------------------------------------------------------------------------
# Vault (the same store ``jarvis vault set`` writes)
# ---------------------------------------------------------------------------


def _vault_ready(config: Any) -> None:
    """Refuse unless ``jarvis vault`` and the secret proxy read the same file,
    and an existing vault decrypts (``_load_vault`` would read a broken one as
    empty and the next save would erase it)."""
    try:
        import cryptography.fernet  # noqa: F401
    except ImportError:
        raise HTTPException(
            409,
            "This install cannot store an access key (the cryptography package "
            "is missing); add the service without a key or install it",
        ) from None
    from openjarvis.cli import vault_cmd
    from openjarvis.security.secret_proxy import EncryptedFileVault

    sec = config.security
    cfg = sec.secret_proxy
    key_path = Path(cfg.key_path or sec.vault_key_path)
    vault_path = Path(cfg.vault_path or key_path.parent / "vault.enc")
    if (vault_path.resolve(), key_path.resolve()) != (
        Path(vault_cmd._VAULT_FILE).resolve(),
        Path(vault_cmd._VAULT_KEY_FILE).resolve(),
    ):
        raise HTTPException(
            409,
            "The credential store in the settings is not the one the app writes "
            "to; set the access key with `jarvis vault set` instead",
        )
    if vault_path.exists() and key_path.exists():
        try:
            EncryptedFileVault(vault_path, key_path).check_available()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(409, str(exc)) from exc


def _vault_set(key: str, value: str) -> None:
    from openjarvis.cli import vault_cmd

    data = vault_cmd._load_vault()
    data[key] = value
    vault_cmd._save_vault(data)


def _vault_drop(key: str) -> None:
    from openjarvis.cli import vault_cmd

    data = vault_cmd._load_vault()
    if key in data:
        del data[key]
        vault_cmd._save_vault(data)


# ---------------------------------------------------------------------------
# Live reload — the one seam
# ---------------------------------------------------------------------------


def reload_mcp_tools(app: Any, config: Any) -> List[str]:
    """Swap the running server's MCP tools for what ``config`` now lists.

    Reuses ``load_mcp_tools_from_config`` (the loader every start-up site
    uses) and replaces, in place: the serve agent's tool list and executor, the
    runtime's ``mcp_tools`` / ``_mcp_clients`` and the managed-agent discovery
    cache. The old clients are closed after the swap. Applies the same
    ``[tools] enabled`` gate ``jarvis serve`` applies at start; returns the
    names that gate kept the agent from being offered.
    """
    from openjarvis.cli.serve import _resolve_allowed_tools, _with_local_research_tool
    from openjarvis.mcp.loader import load_mcp_tools_from_config
    from openjarvis.security.secret_proxy import proxy_from_config
    from openjarvis.security.taint import trusts_local_mcp
    from openjarvis.server.agent_manager_routes import _mcp_state_lock

    state = app.state
    tools, clients = load_mcp_tools_from_config(
        config.tools.mcp,
        secret_proxy=proxy_from_config(config),
        trust_local=trusts_local_mcp(config.security),
    )
    # The app on its own runs research in-process, not over MCP: an MCP edit keeps it.
    tools = _with_local_research_tool(config, tools)
    allowed, configured = _resolve_allowed_tools(config)
    offered = [t for t in tools if not configured or t.spec.name in allowed]
    gated_out = [t.spec.name for t in tools if t not in offered]

    with _mcp_state_lock(state, "_mcp_discovery_lock"):
        old_ids = {id(t) for t in getattr(state, "mcp_tools", []) or []}
        state.mcp_tools = list(tools)
        state._mcp_tools_cache = None
        with _mcp_state_lock(state, "_mcp_clients_lock"):
            old_clients = list(getattr(state, "_mcp_clients", []) or [])
            state._mcp_clients = list(clients)

        agent = getattr(state, "agent", None)
        if agent is not None and hasattr(agent, "_tools"):
            kept = [t for t in agent._tools if id(t) not in old_ids]
            names = {t.spec.name for t in kept}
            for tool in offered:
                if tool.spec.name not in names:
                    kept.append(tool)
                    names.add(tool.spec.name)
            agent._tools[:] = kept
            executor = getattr(agent, "_executor", None)
            if executor is not None:
                executor._tools = {t.spec.name: t for t in kept}
            agent._mcp_clients = list(clients)

    for client in old_clients:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            logger.debug("MCP client close failed", exc_info=True)
    return gated_out


def _apply_live(request: Request, servers: List[Any], proxy_on: bool) -> Dict[str, Any]:
    """Point the live config at the new list and swap the tools."""
    config = request.app.state.config
    config.tools.mcp.servers = json.dumps(
        servers, separators=(",", ":"), ensure_ascii=False
    )
    if proxy_on:
        config.security.secret_proxy.enabled = True
    # Other callers of load_config() (the managed-agent routes) re-read disk.
    from openjarvis.core import config as cfgmod

    clear = getattr(cfgmod.load_config, "cache_clear", None)
    if clear is not None:
        clear()
    try:
        gated = reload_mcp_tools(request.app, config)
    except Exception as exc:  # noqa: BLE001 - saved, but not live
        logger.warning("MCP tool reload failed: %s", exc)
        return {"live": False, "warning": str(exc), "gated_out": []}
    return {"live": True, "gated_out": gated}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _summary(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": entry.get("name", ""),
        "url": entry.get("url", ""),
        "include_tools": list(entry.get("include_tools") or []),
        "token_set": bool(entry.get("token")),
    }


@router.get("")
def list_servers(request: Request) -> Dict[str, Any]:
    """The remote servers in the config. Never a token or a vault value."""
    config = request.app.state.config
    return {
        "enabled": bool(config.tools.mcp.enabled),
        "servers": [
            _summary(s) for s in _read_servers(_config_path()) if _is_remote(s)
        ],
    }


@router.post("/discover", dependencies=[Depends(_require_writer)])
def discover(body: _DiscoverBody) -> Dict[str, Any]:
    """Connect and list the tools on offer. Persists nothing."""
    return {"tools": _discover(_clean_url(body.url), _clean_token(body.token))}


@router.post("", status_code=201, dependencies=[Depends(_require_writer)])
def add_server(body: _AddBody, request: Request) -> Dict[str, Any]:
    name = _clean_name(body.name)
    url = _clean_url(body.url)
    token = _clean_token(body.token)
    chosen = list(dict.fromkeys(body.include_tools))
    if not chosen:
        raise HTTPException(422, "Tick at least one tool the assistant may use")
    offered = {t["name"] for t in _discover(url, token)}
    unknown = [n for n in chosen if n not in offered]
    if unknown:
        raise HTTPException(
            422, f"The service does not offer: {', '.join(sorted(unknown))}"
        )

    config = request.app.state.config
    path = _config_path()
    entry: Dict[str, Any] = {"name": name, "url": url, "include_tools": chosen}
    with _WRITE_LOCK:
        servers = _read_servers(path)
        if any(isinstance(s, dict) and s.get("name") == name for s in servers):
            raise HTTPException(409, f"A service called {name!r} is already set up")
        proxy_on = bool(config.security.secret_proxy.enabled)
        turned_on = False
        key = _vault_key(name)
        if token:
            from openjarvis.security.secret_proxy import placeholder_for

            _vault_ready(config)
            _vault_set(key, token)
            entry["token"] = placeholder_for(key)
            turned_on = not proxy_on
        try:
            _write_config(path, servers + [entry], enable_secret_proxy=turned_on)
        except BaseException:
            if token:
                _vault_drop(key)
            raise
        result = _apply_live(request, servers + [entry], turned_on or proxy_on)
    return {
        **_summary(entry),
        **result,
        "secret_proxy_turned_on": turned_on,
    }


@router.delete("/{name}", dependencies=[Depends(_require_writer)])
def remove_server(name: str, request: Request) -> Dict[str, Any]:
    path = _config_path()
    with _WRITE_LOCK:
        servers = _read_servers(path)
        target = next(
            (s for s in servers if _is_remote(s) and s.get("name") == name), None
        )
        if target is None:
            raise HTTPException(404, f"No service called {name!r}")
        rest = [s for s in servers if s is not target]
        _write_config(path, rest)
        from openjarvis.security.secret_proxy import placeholder_for

        # Only the entry this route made; a shared placeholder is not ours.
        if target.get("token") == placeholder_for(_vault_key(name)):
            _vault_drop(_vault_key(name))
        result = _apply_live(request, rest, False)
    return {"name": name, "removed": True, **result}


__all__ = ["reload_mcp_tools", "router"]
