"""ACP permission policy: kind → class → tier, and the auto-approve bars."""

from __future__ import annotations

import pytest

from openjarvis.acp.policy import (
    ACPPermissionPolicy,
    classify_request,
    resolve_policy,
    tier_for,
)
from openjarvis.core.config import JarvisConfig
from openjarvis.security.approval_policy import (
    DESTRUCTIVE,
    INSTALL,
    NETWORK,
    READ,
    WRITE,
)
from openjarvis.tools.approval_store import TIER_HIGH, TIER_LOW, TIER_MEDIUM


def request(kind: str, command: str = "", title: str = "t") -> dict:
    call = {"toolCallId": "c1", "title": title, "kind": kind}
    if command:
        call["rawInput"] = {"command": command}
    return {"sessionId": "s", "toolCall": call, "options": []}


@pytest.mark.parametrize(
    "kind,command,expected",
    [
        ("read", "", READ),
        ("search", "", READ),
        ("fetch", "", NETWORK),
        ("edit", "", WRITE),
        ("move", "", WRITE),
        ("delete", "", DESTRUCTIVE),
        ("other", "", WRITE),
        ("execute", "", WRITE),
        ("execute", "ls -la", READ),
        ("execute", "curl https://example.com", NETWORK),
        ("execute", "pip install requests", INSTALL),
        ("execute", "rm -rf /tmp/x", DESTRUCTIVE),
        ("execute", "git push origin main", NETWORK),
    ],
)
def test_classify(kind, command, expected):
    assert classify_request(request(kind, command)) == expected


def test_unknown_kind_is_a_write():
    assert classify_request(request("teleport")) == WRITE


def test_execute_without_a_command_keeps_its_kind_class():
    params = request("execute")
    params["toolCall"]["rawInput"] = {"path": "x"}
    assert classify_request(params) == WRITE


def test_tiers_follow_the_class():
    assert tier_for(READ) == TIER_LOW
    assert tier_for(WRITE) == TIER_MEDIUM
    assert tier_for(NETWORK) == TIER_MEDIUM
    assert tier_for(INSTALL) == TIER_HIGH
    assert tier_for(DESTRUCTIVE) == TIER_HIGH


def test_disabled_policy_parks_everything_high():
    policy = ACPPermissionPolicy()
    assert policy.auto_allow(request("read")) is False
    assert policy.tier(request("read")) == TIER_HIGH


@pytest.mark.parametrize(
    "context,kind,command,allowed",
    [
        ("interactive", "read", "", True),
        ("interactive", "execute", "ls", True),
        ("interactive", "edit", "", True),
        ("interactive", "fetch", "", False),
        ("interactive", "delete", "", False),
        ("autonomous", "read", "", True),
        ("autonomous", "edit", "", False),
        ("headless", "read", "", False),
    ],
)
def test_bars_decide_what_runs_unasked(context, kind, command, allowed):
    policy = ACPPermissionPolicy(enabled=True, context=context)
    assert policy.auto_allow(request(kind, command)) is allowed


def test_install_never_auto_approves_whatever_the_bar():
    policy = ACPPermissionPolicy(
        enabled=True, context="interactive",
        bars={"interactive": DESTRUCTIVE, "autonomous": READ, "headless": "none"},
    )
    assert policy.auto_allow(request("execute", "npm install left-pad")) is False
    assert policy.auto_allow(request("execute", "rm -rf /tmp/x")) is True


def test_from_config_reads_the_shared_bars_and_kind_overrides():
    config = JarvisConfig()
    assert resolve_policy(config) is None

    config.acp.permissions.enabled = True
    config.acp.permissions.context = "interactive"
    config.acp.permissions.kinds = {"fetch": READ}
    config.security.approval_policy.interactive = READ

    policy = resolve_policy(config)
    assert policy is not None
    assert policy.bars["interactive"] == READ
    assert policy.classify(request("fetch")) == READ
    assert policy.auto_allow(request("fetch")) is True
    assert policy.auto_allow(request("edit")) is False


def test_an_unknown_context_falls_back_to_autonomous():
    config = JarvisConfig()
    config.acp.permissions.enabled = True
    config.acp.permissions.context = "wishful"
    assert resolve_policy(config).context == "autonomous"
