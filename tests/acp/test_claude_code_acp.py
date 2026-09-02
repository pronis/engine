"""The claude-code-acp dialect: what its wire shapes do to the ACP client.

`@zed-industries/claude-code-acp` speaks the same protocol 1 as the agent
`tests/acp/fake_agent.py` imitates, but not the same dialect. The payloads
below are recorded verbatim from version 0.16.2 driven over stdio, and the
tests pin the two places the difference is load-bearing: a permission request
carrying no `kind` at all, and an options list that offers `allow_always`
first.

`test_handshake_and_capabilities` drives the real adapter when it is
installed; everything else is offline.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from openjarvis.acp.permissions import PermissionBridge, select_option
from openjarvis.acp.policy import ACPPermissionPolicy, classify_request
from openjarvis.security.approval_policy import DESTRUCTIVE, READ, WRITE
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    TIER_HIGH,
    ApprovalStore,
)

ADAPTER = shutil.which("claude-code-acp")

# Recorded from claude-code-acp 0.16.2: `rm <path>` awaiting permission. Note
# the absent `kind` — the adapter sends only toolCallId, title and rawInput.
RM_REQUEST = {
    "sessionId": "9e8687dd-c88a-416c-98c3-47596071fbc7",
    "toolCall": {
        "toolCallId": "toolu_01Xds7HgVk5sWpw3NgcfrJud",
        "title": "`rm /tmp/acp-victim.txt`",
        "rawInput": {
            "command": "rm /tmp/acp-victim.txt",
            "description": "Remove acp-victim.txt",
        },
    },
    "options": [
        {"kind": "allow_always", "name": "Always Allow", "optionId": "allow_always"},
        {"kind": "allow_once", "name": "Allow", "optionId": "allow"},
        {"kind": "reject_once", "name": "Reject", "optionId": "reject"},
    ],
}


def _request(command: str) -> dict:
    params = json.loads(json.dumps(RM_REQUEST))
    params["toolCall"]["rawInput"]["command"] = command
    params["toolCall"]["title"] = f"`{command}`"
    return params


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


@pytest.mark.parametrize(
    "command,expected",
    [
        ("rm /tmp/acp-victim.txt", DESTRUCTIVE),
        ("ls -la", WRITE),
        ("echo hello", WRITE),
    ],
)
def test_a_kindless_request_is_classified_by_its_command(command, expected):
    """No `kind` means the command decides — and never softens the class.

    A kindless call maps to `other` (write); the command may only raise that,
    so `rm` is destructive while `ls` stays at write rather than dropping to
    read on an agent that never said what it was doing.
    """
    assert classify_request(_request(command)) == expected


def test_a_kindless_rm_is_not_auto_approved_at_the_interactive_bar():
    policy = ACPPermissionPolicy(enabled=True, context="interactive")
    assert policy.classify(RM_REQUEST) == DESTRUCTIVE
    assert policy.tier(RM_REQUEST) == TIER_HIGH
    assert policy.auto_allow(RM_REQUEST) is False
    # The same bar does auto-approve what the adapter's own kinds call a read.
    read = json.loads(json.dumps(RM_REQUEST))
    read["toolCall"]["kind"] = "read"
    del read["toolCall"]["rawInput"]
    assert policy.classify(read) == READ
    assert policy.auto_allow(read) is True


def test_always_allow_offered_first_is_not_the_option_taken(store):
    """The adapter lists `allow_always` first; the bridge still answers once."""
    bridge = PermissionBridge(store, timeout=5)
    store.set_permission(
        f"acp_tool_call:other:{RM_REQUEST['toolCall']['title']}",
        DECISION_ALWAYS_APPROVE,
    )
    response = bridge.decide(RM_REQUEST)
    assert response == {"outcome": {"outcome": "selected", "optionId": "allow"}}


def test_reject_uses_the_adapters_option_id():
    assert select_option(RM_REQUEST["options"], False) == {
        "outcome": {"outcome": "selected", "optionId": "reject"}
    }


@pytest.mark.skipif(ADAPTER is None, reason="claude-code-acp is not installed")
def test_handshake_and_capabilities():
    """`initialize` against the real adapter — no session, no model, no cost."""
    from openjarvis.acp.client import PROTOCOL_VERSION

    request = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": {"name": "openjarvis", "version": "test"},
        },
    }
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    proc = subprocess.run(
        [ADAPTER],
        input=json.dumps(request) + "\n",
        capture_output=True, text=True, timeout=120, env=env,
    )
    first = json.loads(proc.stdout.splitlines()[0])
    result = first["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["agentInfo"]["name"] == "@zed-industries/claude-code-acp"
    # The adapter advertises MCP over http and sse, so ACPClient.new_session
    # passes url-shaped servers through instead of dropping them.
    assert result["agentCapabilities"]["mcpCapabilities"] == {
        "http": True, "sse": True,
    }
