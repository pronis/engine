"""Placeholder credentials with substitution at the outermost boundary.

Patch #11 audited *where* credentials live and how the files are permissioned.
This is the stronger form of the same requirement, in the shape NanoClaw's
OneCLI proves: the agent process never holds a real secret at all.

A config value may be written as an opaque placeholder::

    {"name": "ha", "url": "https://ha.local/mcp",
     "token": "{{oj:secret:HOME_ASSISTANT_TOKEN}}"}

Everything on the agent side — the config dict, the transport object, the
server digest patch #3 hashes, an audit row, an SSE frame — keeps that
string. Only the proxy, called from inside the transport at the instant the
request leaves the process, ever sees the real value, and it does not cache
it: a resolved secret lives for the length of one call.

``preflight`` is the loud half. A spawn whose config carries placeholders the
vault cannot answer raises :class:`VaultUnavailableError` *before* the process
starts, naming the vault, rather than letting a placeholder travel to a remote
server and fail as an opaque 401 deep inside a tool call.

Off (``[security.secret_proxy] enabled = false``, the default) nothing in this
module is reachable and every call site behaves exactly as upstream.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence

# Deliberately narrow: a name is an identifier, so a placeholder can never be
# confused with — or smuggle — a value.
_PLACEHOLDER = re.compile(r"\{\{oj:secret:([A-Za-z0-9_.-]{1,128})\}\}")

__all__ = [
    "VaultUnavailableError",
    "SecretVault",
    "EncryptedFileVault",
    "SecretProxy",
    "placeholder_for",
    "placeholder_names",
    "has_placeholder",
    "proxy_from_config",
    "proxy_kwargs",
]


def placeholder_for(name: str) -> str:
    """Return the opaque placeholder standing in for secret ``name``."""
    return f"{{{{oj:secret:{name}}}}}"


def placeholder_names(value: Any) -> List[str]:
    """Every secret name referenced by ``value``, walking dicts and lists.

    Order is first-seen and duplicates are dropped, so the list reads as the
    set of names a spawn depends on.
    """
    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            for match in _PLACEHOLDER.finditer(node):
                name = match.group(1)
                if name not in found:
                    found.append(name)
        elif isinstance(node, Mapping):
            for item in node.values():
                walk(item)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(value)
    return found


def has_placeholder(value: Any) -> bool:
    """True when ``value`` references at least one secret."""
    return bool(placeholder_names(value))


class VaultUnavailableError(RuntimeError):
    """The vault could not answer — raised instead of running on placeholders.

    The message always names the vault, because the operator's next move is to
    go look at that file, not at the agent that failed.
    """

    def __init__(
        self,
        vault: str,
        reason: str,
        names: Sequence[str] = (),
    ) -> None:
        self.vault = vault
        self.reason = reason
        self.names = list(names)
        detail = f"credential vault {vault!r} is unavailable: {reason}"
        if self.names:
            detail += f"; unresolved placeholders: {', '.join(self.names)}"
        super().__init__(detail)


class SecretVault(Protocol):
    """Where real credential values come from."""

    @property
    def name(self) -> str:
        """Human-readable identity, quoted in every failure message."""

    def check_available(self) -> None:
        """Raise :class:`VaultUnavailableError` when the vault cannot be read."""

    def get(self, name: str) -> Optional[str]:
        """Return the value for ``name``, or None when it holds no such entry."""


class EncryptedFileVault:
    """``jarvis vault`` on disk: Fernet-encrypted JSON plus its key file.

    Nothing is cached. Every :meth:`get` re-reads and re-decrypts, so a
    rotated or revoked credential takes effect on the next call and no
    plaintext copy outlives it.
    """

    def __init__(self, path: Path | str, key_path: Path | str) -> None:
        self._path = Path(path)
        self._key_path = Path(key_path)

    @property
    def name(self) -> str:
        return str(self._path)

    def _read(self) -> Dict[str, Any]:
        if not self._key_path.exists():
            raise VaultUnavailableError(
                self.name, f"key file {self._key_path} is missing"
            )
        if not self._path.exists():
            raise VaultUnavailableError(self.name, "vault file does not exist")
        try:
            from cryptography.fernet import Fernet
        except ImportError as exc:  # pragma: no cover - depends on extras
            raise VaultUnavailableError(
                self.name, f"cryptography is not installed ({exc})"
            ) from exc
        try:
            key = self._key_path.read_bytes().strip()
            plaintext = Fernet(key).decrypt(self._path.read_bytes())
            data = json.loads(plaintext.decode())
        except Exception as exc:
            # Never echo the exception's payload — a Fernet error can carry
            # ciphertext, and this message reaches logs.
            raise VaultUnavailableError(
                self.name, f"could not be decrypted ({type(exc).__name__})"
            ) from exc
        if not isinstance(data, dict):
            raise VaultUnavailableError(self.name, "contents are not a JSON object")
        return data

    def check_available(self) -> None:
        self._read()

    def get(self, name: str) -> Optional[str]:
        value = self._read().get(name)
        return None if value is None else str(value)


class SecretProxy:
    """Substitutes real values into placeholders, at the boundary, per call."""

    def __init__(self, vault: SecretVault) -> None:
        self._vault = vault

    @property
    def vault_name(self) -> str:
        return self._vault.name

    def preflight(self, *values: Any) -> List[str]:
        """Check every placeholder in ``values`` resolves; return their names.

        Called before a spawn. Raises :class:`VaultUnavailableError` when the
        vault cannot be read at all, or when it can but holds no entry for a
        name the config asks for — both are the same failure to the operator:
        this process must not start.
        """
        names = placeholder_names(list(values))
        if not names:
            return []
        self._vault.check_available()
        missing = [name for name in names if self._vault.get(name) is None]
        if missing:
            raise VaultUnavailableError(
                self._vault.name, "has no entry for every referenced secret", missing
            )
        return names

    def substitute(self, value: Any) -> Any:
        """Return ``value`` with every placeholder replaced by its real value.

        The result is for immediate use by the caller making the request. It
        is never written back onto the object it came from.
        """
        if isinstance(value, str):
            return _PLACEHOLDER.sub(self._resolve, value)
        if isinstance(value, Mapping):
            return {key: self.substitute(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            substituted = [self.substitute(item) for item in value]
            return type(value)(substituted) if isinstance(value, tuple) else substituted
        return value

    def _resolve(self, match: "re.Match[str]") -> str:
        name = match.group(1)
        resolved = self._vault.get(name)
        if resolved is None:
            raise VaultUnavailableError(
                self._vault.name, "has no entry for every referenced secret", [name]
            )
        return resolved


def proxy_kwargs(
    proxy: Optional[SecretProxy], cfg: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """Extra transport kwargs for an MCP server; empty when the proxy is off.

    Empty matters: with the flag off the transport is constructed exactly as
    upstream constructs it, down to the keyword list. ``cfg`` opts a stdio
    server's ``env`` in — upstream ignores that key entirely, so it only
    reaches the child once placeholders are in play.
    """
    if proxy is None:
        return {}
    kwargs: Dict[str, Any] = {"secret_proxy": proxy}
    env = cfg.get("env") if isinstance(cfg, Mapping) else None
    if env:
        kwargs["env"] = env
    return kwargs


def proxy_from_config(config: Any) -> Optional[SecretProxy]:
    """Build the proxy from ``[security.secret_proxy]``; None = upstream.

    ``vault_path`` empty falls back to the ``jarvis vault`` store beside the
    key path already configured in ``[security] vault_key_path``.
    """
    security = getattr(config, "security", None)
    cfg = getattr(security, "secret_proxy", None)
    if cfg is None or not getattr(cfg, "enabled", False):
        return None
    key_path = Path(getattr(cfg, "key_path", "") or security.vault_key_path)
    path = Path(getattr(cfg, "vault_path", "") or key_path.parent / "vault.enc")
    return SecretProxy(EncryptedFileVault(path, key_path))
