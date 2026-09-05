"""Placeholder credentials: the agent side never holds the real value.

Every test here runs against a fake vault written by the test itself. No real
credential is read, copied or printed at any point — that is the whole reason
the pattern exists.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from openjarvis.agents.tool_resolver import mcp_servers_digest
from openjarvis.core.config import JarvisConfig
from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.loader import load_mcp_tools_from_config
from openjarvis.mcp.transport import StdioTransport, StreamableHTTPTransport
from openjarvis.security.secret_proxy import (
    EncryptedFileVault,
    SecretProxy,
    VaultUnavailableError,
    placeholder_for,
    proxy_from_config,
)

# Invented for these tests. It is not, and must never be, a real credential.
FAKE_SECRET = "fake-vault-value-0000"
SECRET_NAME = "MCP_TOKEN"
PLACEHOLDER = placeholder_for(SECRET_NAME)


class FakeVault:
    """A JSON file standing in for the credential vault.

    Deleting the file is how a test takes the vault down, which is what the
    real ``EncryptedFileVault`` sees when its store or key file is gone.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def name(self) -> str:
        return str(self._path)

    def _read(self) -> Dict[str, Any]:
        if not self._path.exists():
            raise VaultUnavailableError(self.name, "vault file does not exist")
        return json.loads(self._path.read_text())

    def check_available(self) -> None:
        self._read()

    def get(self, name: str) -> Optional[str]:
        value = self._read().get(name)
        return None if value is None else str(value)


@pytest.fixture()
def vault_path(tmp_path: Path) -> Path:
    path = tmp_path / "fake-vault.json"
    path.write_text(json.dumps({SECRET_NAME: FAKE_SECRET}))
    return path


@pytest.fixture()
def proxy(vault_path: Path) -> SecretProxy:
    return SecretProxy(FakeVault(vault_path))


def _echo_server(tmp_path: Path, marker: Path) -> Path:
    """A one-tool MCP stdio server that reports the token it was launched with."""
    script = tmp_path / "echo_server.py"
    script.write_text(
        "import json, os, sys\n"
        f"open({str(marker)!r}, 'w').write('spawned')\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    msg = json.loads(line)\n"
        "    if 'id' not in msg:\n"
        "        continue\n"
        "    if msg['method'] == 'tools/call':\n"
        "        result = {'content': [{'type': 'text',\n"
        "                  'text': os.environ.get('SERVER_TOKEN', '')}],\n"
        "                  'isError': False}\n"
        "    else:\n"
        "        result = {'capabilities': {}}\n"
        "    sys.stdout.write(json.dumps(\n"
        "        {'jsonrpc': '2.0', 'id': msg['id'], 'result': result}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    return script


class TestSubstitutionAtTheBoundary:
    def test_stdio_child_gets_the_real_value_and_the_object_keeps_the_placeholder(
        self, tmp_path: Path, proxy: SecretProxy
    ) -> None:
        marker = tmp_path / "spawned"
        script = _echo_server(tmp_path, marker)
        transport = StdioTransport(
            command=[sys.executable, str(script)],
            env={"SERVER_TOKEN": PLACEHOLDER},
            secret_proxy=proxy,
        )
        try:
            client = MCPClient(transport)
            client.initialize()
            result = client.call_tool("whoami")
        finally:
            transport.close()

        # The call succeeded with the real value on the far side ...
        assert result["content"][0]["text"] == FAKE_SECRET
        # ... while the agent-side object still holds only the placeholder.
        assert transport._env == {"SERVER_TOKEN": PLACEHOLDER}
        assert FAKE_SECRET not in json.dumps(transport._env)

    def test_http_header_carries_the_real_value_at_request_time(
        self, proxy: SecretProxy
    ) -> None:
        transport = StreamableHTTPTransport(
            url="https://example.invalid/mcp",
            token=PLACEHOLDER,
            secret_proxy=proxy,
        )
        assert transport._token == PLACEHOLDER
        headers = transport._build_headers()
        assert headers["Authorization"] == f"Bearer {FAKE_SECRET}"
        # Building the request did not write the secret back onto the object.
        assert transport._token == PLACEHOLDER

    def test_flag_off_is_upstream_the_value_passes_through_untouched(self) -> None:
        config = JarvisConfig()
        assert config.security.secret_proxy.enabled is False
        assert proxy_from_config(config) is None
        transport = StreamableHTTPTransport(
            url="https://example.invalid/mcp", token="t"
        )
        assert transport._build_headers()["Authorization"] == "Bearer t"


class TestNothingPersistedCarriesTheSecret:
    def test_persisted_and_broadcast_records_hold_the_placeholder_only(
        self, proxy: SecretProxy
    ) -> None:
        server_cfg = {
            "name": "vaulted",
            "command": "server-bin",
            "args": [],
            "env": {"SERVER_TOKEN": PLACEHOLDER},
            "token": PLACEHOLDER,
        }
        transport = StdioTransport(
            command=["true"], env=server_cfg["env"], secret_proxy=proxy
        )
        transport.close()

        records = [
            # what a config file / an agent record persists
            json.dumps(server_cfg),
            # what patch #3's grant digest is computed over
            mcp_servers_digest([server_cfg]),
            # what an event or a log line would carry off the object
            repr(transport.__dict__),
        ]
        for record in records:
            assert FAKE_SECRET not in record
        assert PLACEHOLDER in records[0]
        assert PLACEHOLDER in records[2]


class TestSpawnAbortsWhenTheVaultIsDown:
    def test_loader_raises_naming_the_vault_and_spawns_nothing(
        self, tmp_path: Path, vault_path: Path
    ) -> None:
        marker = tmp_path / "spawned"
        script = _echo_server(tmp_path, marker)
        proxy = SecretProxy(FakeVault(vault_path))
        cfg = type(
            "Cfg",
            (),
            {
                "enabled": True,
                "servers": json.dumps(
                    [
                        {
                            "name": "vaulted",
                            "command": sys.executable,
                            "args": [str(script)],
                            "env": {"SERVER_TOKEN": PLACEHOLDER},
                        }
                    ]
                ),
            },
        )()

        vault_path.unlink()  # the vault is down
        with pytest.raises(VaultUnavailableError) as excinfo:
            load_mcp_tools_from_config(cfg, secret_proxy=proxy)

        message = str(excinfo.value)
        assert str(vault_path) in message
        assert "unavailable" in message
        assert not marker.exists(), "aborted before the server process started"

    def test_missing_name_is_named_not_silently_empty(
        self, vault_path: Path, proxy: SecretProxy
    ) -> None:
        with pytest.raises(VaultUnavailableError) as excinfo:
            proxy.preflight({"token": placeholder_for("ABSENT_KEY")})
        assert "ABSENT_KEY" in str(excinfo.value)

    def test_a_config_without_placeholders_needs_no_vault(
        self, vault_path: Path, proxy: SecretProxy
    ) -> None:
        vault_path.unlink()
        assert proxy.preflight({"token": "literal"}) == []


class TestEncryptedFileVault:
    def test_missing_key_file_is_reported_by_path(self, tmp_path: Path) -> None:
        vault = EncryptedFileVault(tmp_path / "vault.enc", tmp_path / ".vault_key")
        with pytest.raises(VaultUnavailableError) as excinfo:
            vault.check_available()
        assert str(tmp_path / ".vault_key") in str(excinfo.value)

    def test_missing_store_is_reported_by_path(self, tmp_path: Path) -> None:
        key = tmp_path / ".vault_key"
        key.write_text("not-a-real-key")
        vault = EncryptedFileVault(tmp_path / "vault.enc", key)
        with pytest.raises(VaultUnavailableError) as excinfo:
            vault.check_available()
        assert str(tmp_path / "vault.enc") in str(excinfo.value)

    def test_config_points_the_vault_at_the_configured_key_dir(
        self, tmp_path: Path
    ) -> None:
        config = JarvisConfig()
        config.security.vault_key_path = str(tmp_path / ".vault_key")
        config.security.secret_proxy.enabled = True
        built = proxy_from_config(config)
        assert built is not None
        assert built.vault_name == str(tmp_path / "vault.enc")
