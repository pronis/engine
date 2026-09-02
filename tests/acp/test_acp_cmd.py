"""``jarvis acp`` — listing configured agents and driving one against a prompt."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.cli.acp_cmd import acp
from openjarvis.core.config import JarvisConfig

FAKE = Path(__file__).with_name("fake_agent.py")


@pytest.fixture
def config(tmp_path, monkeypatch):
    cfg = JarvisConfig()
    cfg.acp.agents = {
        "fake": {"command": sys.executable, "args": [str(FAKE)]},
        "absent": {"command": "no-such-acp-agent-binary"},
    }
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(
        "openjarvis.tools.proactive_tools.get_store",
        lambda: _store(tmp_path),
    )
    return cfg


def _store(tmp_path):
    from openjarvis.tools.approval_store import ApprovalStore

    return ApprovalStore(str(tmp_path / "approvals.db"))


def test_agents_lists_what_is_configured(config):
    result = CliRunner().invoke(acp, ["agents"])
    assert result.exit_code == 0
    assert "fake:" in result.output
    assert "absent: no-such-acp-agent-binary  (not on PATH)" in result.output


def test_agents_says_so_when_none_are_configured(config):
    config.acp.agents = {}
    result = CliRunner().invoke(acp, ["agents"])
    assert result.exit_code == 0
    assert "No ACP agents configured" in result.output


def test_run_drives_the_agent_and_prints_its_answer(config, tmp_path):
    result = CliRunner().invoke(
        acp, ["run", "--agent", "fake", "--cwd", str(tmp_path), "hello"]
    )
    assert result.exit_code == 0, result.output
    assert "Hello world" in result.output


def test_run_reports_a_stop_reason_that_is_not_a_turn(config, tmp_path):
    result = CliRunner().invoke(
        acp, ["run", "--agent", "fake", "--cwd", str(tmp_path), "nonsense"]
    )
    assert result.exit_code != 0
    assert "Agent stopped: refusal" in result.output


def test_run_rejects_an_unknown_agent(config, tmp_path):
    result = CliRunner().invoke(acp, ["run", "--agent", "ghost", "hello"])
    assert result.exit_code != 0
    assert "Unknown ACP agent" in result.output


def test_run_without_any_agent_configured_explains_the_section(config):
    config.acp.agents = {}
    result = CliRunner().invoke(acp, ["run", "hello"])
    assert result.exit_code != 0
    assert "[acp.agents]" in result.output


def test_a_bad_mcp_server_list_does_not_block_the_agent(config, tmp_path):
    config.tools.mcp.enabled = True
    config.tools.mcp.servers = "{not json"
    result = CliRunner().invoke(
        acp, ["run", "--agent", "fake", "--cwd", str(tmp_path), "hello"]
    )
    assert result.exit_code == 0, result.output
    assert "Hello world" in result.output
