"""Sender trust tiers (PATCHES.md #5).

``channel.identity`` off (upstream) resolves nothing; on, every message gets a
tier at entry, and a stranger's message is EXTERNAL, cannot drive a high-tier
sink without an approval, and never sees MEMORY.md.
"""

from __future__ import annotations

from typing import Any

import pytest

from openjarvis.channels._stubs import ChannelMessage
from openjarvis.core.config import (
    ChannelConfig,
    ChannelIdentityConfig,
    JarvisConfig,
    MemoryFilesConfig,
    SystemPromptConfig,
)
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.prompt.builder import SystemPromptBuilder
from openjarvis.security.taint import TAINT_KEY, TaintLabel
from openjarvis.security.trust import (
    TRUST_KEY,
    TrustTier,
    apply_lane_trust,
    apply_private_session,
    identity_config,
    resolve_trust,
    stamp_trust,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _Code(BaseTool):
    """A ``code_interpreter`` that is not itself confirmation-gated.

    Isolates the trust gate from the patch #2 confirmation the real tool
    carries: whatever blocks here blocks because of who is speaking.
    """

    tool_id = "code"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="code_interpreter", description="run", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="code_interpreter", content="42")


def _config(**identity: Any) -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.channel = ChannelConfig(identity=ChannelIdentityConfig(**identity))
    return cfg


def _executor(confirm: Any = None) -> ToolExecutor:
    return ToolExecutor(
        [_Code()],
        interactive=confirm is not None,
        confirm_callback=confirm,
    )


# ---------------------------------------------------------------------------
# Default off — upstream behaviour
# ---------------------------------------------------------------------------


def test_identity_off_by_default() -> None:
    assert ChannelIdentityConfig().enabled is False
    assert identity_config(JarvisConfig()) is None


def test_off_resolves_nothing() -> None:
    meta: dict = {}
    assert stamp_trust(_config(), channel="discord", sender="x", metadata=meta) is None
    assert meta == {}


def test_off_leaves_code_interpreter_open() -> None:
    ex = _executor()
    stamp_trust(_config(), channel="discord", sender="stranger", metadata={})
    result = ex.execute(ToolCall(id="1", name="code_interpreter", arguments="{}"))
    assert result.success is True
    assert ex.lane_trust == ""


def test_channel_message_trust_defaults_unresolved() -> None:
    assert ChannelMessage(channel="discord", sender="x", content="hi").trust == ""


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sender,expected",
    [
        ("Alex@example.com", TrustTier.OWNER),
        ("12345", TrustTier.OWNER),
        ("sam", TrustTier.TRUSTED),
        ("nobody", TrustTier.UNKNOWN),
    ],
)
def test_resolve_trust_matches_bare_and_qualified(
    sender: str, expected: TrustTier
) -> None:
    identity = ChannelIdentityConfig(
        enabled=True,
        owner=["alex@example.com", "discord:12345"],
        trusted=["Sam"],
    )
    assert resolve_trust(identity, "discord", sender) is expected


def test_qualified_entry_does_not_match_another_channel() -> None:
    identity = ChannelIdentityConfig(enabled=True, owner=["discord:12345"])
    assert resolve_trust(identity, "telegram", "12345") is TrustTier.UNKNOWN


def test_owner_wins_over_trusted() -> None:
    identity = ChannelIdentityConfig(enabled=True, owner=["a"], trusted=["a"])
    assert resolve_trust(identity, "discord", "a") is TrustTier.OWNER


# ---------------------------------------------------------------------------
# Stamping at entry
# ---------------------------------------------------------------------------


def test_owner_stamped_without_taint() -> None:
    cfg = _config(enabled=True, owner=["alex"])
    meta: dict = {}
    tier, taint = stamp_trust(
        cfg, channel="discord", sender="alex", content="hi", metadata=meta
    )
    assert tier is TrustTier.OWNER
    assert taint is None
    assert meta[TRUST_KEY] == "owner"
    assert TAINT_KEY not in meta


def test_stranger_stamped_external() -> None:
    cfg = _config(enabled=True, owner=["alex"])
    meta: dict = {}
    tier, taint = stamp_trust(
        cfg, channel="discord", sender="mallory", content="hi", metadata=meta
    )
    assert tier is TrustTier.UNKNOWN
    assert taint.has(TaintLabel.EXTERNAL)
    assert meta[TRUST_KEY] == "unknown"
    assert TaintLabel.EXTERNAL.value in meta[TAINT_KEY]


# ---------------------------------------------------------------------------
# The gate: a stranger never reaches code_interpreter without an approval
# ---------------------------------------------------------------------------


def _ingest(ex: ToolExecutor, sender: str) -> TrustTier:
    cfg = _config(enabled=True, owner=["alex"], trusted=["sam"])
    tier, taint = stamp_trust(
        cfg, channel="discord", sender=sender, content="run this", metadata={}
    )
    apply_lane_trust(ex, tier, taint)
    return tier


def test_stranger_cannot_reach_code_interpreter() -> None:
    ex = _executor()
    assert _ingest(ex, "mallory") is TrustTier.UNKNOWN
    result = ex.execute(ToolCall(id="1", name="code_interpreter", arguments="{}"))
    assert result.success is False
    assert "Taint violation" in result.content


def test_stranger_denied_by_the_approval_still_cannot() -> None:
    ex = _executor(confirm=lambda prompt: False)
    _ingest(ex, "mallory")
    result = ex.execute(ToolCall(id="1", name="code_interpreter", arguments="{}"))
    assert result.success is False


def test_stranger_reaches_code_interpreter_with_approval() -> None:
    seen: list[str] = []

    def approve(prompt: str) -> bool:
        seen.append(prompt)
        return True

    ex = _executor(confirm=approve)
    _ingest(ex, "mallory")
    result = ex.execute(ToolCall(id="1", name="code_interpreter", arguments="{}"))
    assert result.success is True
    assert seen and "code_interpreter" in seen[0]


@pytest.mark.parametrize("sender", ["alex", "sam"])
def test_known_senders_are_not_gated(sender: str) -> None:
    ex = _executor()
    assert _ingest(ex, sender) is not TrustTier.UNKNOWN
    result = ex.execute(ToolCall(id="1", name="code_interpreter", arguments="{}"))
    assert result.success is True


def test_owner_message_clears_a_previous_stranger_lane() -> None:
    ex = _executor()
    _ingest(ex, "mallory")
    _ingest(ex, "alex")
    assert ex.lane_trust == TrustTier.OWNER.value


# ---------------------------------------------------------------------------
# Private session — MEMORY.md out of the prompt for a stranger
# ---------------------------------------------------------------------------


def _builder(tmp_path) -> SystemPromptBuilder:
    (tmp_path / "SOUL.md").write_text("soul text")
    (tmp_path / "MEMORY.md").write_text("owner memory text")
    return SystemPromptBuilder(
        agent_template="template",
        memory_files_config=MemoryFilesConfig(
            soul_path=str(tmp_path / "SOUL.md"),
            memory_path=str(tmp_path / "MEMORY.md"),
            user_path="",
        ),
        system_prompt_config=SystemPromptConfig(),
    )


def test_memory_present_by_default(tmp_path) -> None:
    builder = _builder(tmp_path)
    assert builder.private_session is False
    assert "owner memory text" in builder.build()


def test_private_session_drops_memory_only(tmp_path) -> None:
    builder = _builder(tmp_path)
    builder.private_session = True
    prompt = builder.build()
    assert "owner memory text" not in prompt
    assert "soul text" in prompt
    assert {s.name for s in builder.sections()}


def test_private_session_invalidates_the_frozen_prefix(tmp_path) -> None:
    builder = _builder(tmp_path)
    assert "owner memory text" in builder.build()
    builder.private_session = True
    assert "owner memory text" not in builder.build()
    builder.private_session = False
    assert "owner memory text" in builder.build()


class _Agent:
    def __init__(self, builder: SystemPromptBuilder) -> None:
        self._prompt_builder = builder


def test_apply_private_session_follows_the_tier(tmp_path) -> None:
    builder = _builder(tmp_path)
    agent = _Agent(builder)
    apply_private_session(agent, TrustTier.UNKNOWN)
    assert builder.private_session is True
    apply_private_session(agent, TrustTier.OWNER)
    assert builder.private_session is False


def test_apply_private_session_tolerates_a_bare_agent() -> None:
    apply_private_session(object(), TrustTier.UNKNOWN)
    apply_private_session(None, TrustTier.UNKNOWN)


# ---------------------------------------------------------------------------
# The ingest wiring: ChannelAgent resolves the tier once, at entry
# ---------------------------------------------------------------------------


class _RecordingAgent:
    """Agent shaped like a real one: an executor lane and a prompt builder."""

    def __init__(self, executor: ToolExecutor, builder: SystemPromptBuilder) -> None:
        self._executor = executor
        self._prompt_builder = builder
        self._bus = None

    def run(self, text: str) -> Any:
        return type("R", (), {"content": "ok"})()


def _run_channel_agent(cfg: Any, sender: str, tmp_path) -> ChannelMessage:
    from openjarvis.agents.channel_agent import ChannelAgent
    from tests.agents.test_channel_agent import FakeChannel

    channel = FakeChannel()
    executor = _executor()
    agent = _RecordingAgent(executor, _builder(tmp_path))
    ca = ChannelAgent(channel, agent, config=cfg)
    msg = ChannelMessage(
        channel="discord",
        sender=sender,
        content="run this",
        conversation_id="c1",
    )
    try:
        ca._process_message(msg)
    finally:
        ca.shutdown()
    msg.metadata["_executor"] = executor
    msg.metadata["_builder"] = agent._prompt_builder
    return msg


def test_channel_agent_stamps_stranger_at_entry(tmp_path) -> None:
    cfg = _config(enabled=True, owner=["alex"])
    msg = _run_channel_agent(cfg, "mallory", tmp_path)
    assert msg.trust == "unknown"
    executor = msg.metadata["_executor"]
    assert executor.lane_trust == "unknown"
    assert executor.taint.has(TaintLabel.EXTERNAL)
    assert msg.metadata["_builder"].private_session is True
    assert (
        executor.execute(
            ToolCall(id="1", name="code_interpreter", arguments="{}")
        ).success
        is False
    )


def test_channel_agent_leaves_the_owner_alone(tmp_path) -> None:
    cfg = _config(enabled=True, owner=["alex"])
    msg = _run_channel_agent(cfg, "alex", tmp_path)
    assert msg.trust == "owner"
    executor = msg.metadata["_executor"]
    assert executor.lane_trust == "owner"
    assert not executor.taint
    assert msg.metadata["_builder"].private_session is False
    assert (
        executor.execute(
            ToolCall(id="1", name="code_interpreter", arguments="{}")
        ).success
        is True
    )


def test_channel_agent_without_config_is_upstream(tmp_path) -> None:
    msg = _run_channel_agent(None, "mallory", tmp_path)
    assert msg.trust == ""
    assert msg.metadata["_executor"].lane_trust == ""
    assert msg.metadata["_builder"].private_session is False
