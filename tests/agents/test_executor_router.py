"""The agent tick's router policy is consulted with a real candidate list."""

from __future__ import annotations

from typing import List

import pytest

from openjarvis.agents._stubs import AgentResult
from openjarvis.agents.executor import AgentExecutor
from openjarvis.agents.manager import AgentManager
from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.core.registry import AgentRegistry, RouterPolicyRegistry
from tests.agents.fake_engine import FakeEngine
from tests.agents.scenario_harness import FakeSystem

SMALL = "fake-small:1b"
LARGE = "fake-large:70b"


class _RecordingPolicy:
    """Router policy that reports what it was offered and always escalates."""

    offered: List[List[str]] = []

    def __init__(self, available_models=None, **kwargs) -> None:
        self._available = list(available_models or [])
        type(self).offered.append(list(self._available))

    def select_model(self, context) -> str:
        return self._available[-1] if self._available else ""


class _ModelRecordingAgent:
    """Agent that records the model AgentExecutor handed it."""

    accepts_tools = False
    models: List[str] = []

    def __init__(self, engine, model, **kwargs) -> None:
        type(self).models.append(model)

    def run(self, input_text, context=None) -> AgentResult:
        return AgentResult(content="ok")


@pytest.fixture
def registered():
    _RecordingPolicy.offered = []
    _ModelRecordingAgent.models = []
    AgentRegistry.register_value("router_probe", _ModelRecordingAgent)
    RouterPolicyRegistry.register_value("recording", _RecordingPolicy)
    yield


def _tick(tmp_path, config: JarvisConfig, policy: str = "recording") -> None:
    mgr = AgentManager(db_path=str(tmp_path / "agents.db"))
    agent = mgr.create_agent(
        "router-probe",
        agent_type="router_probe",
        config={
            "model": SMALL,
            "router_policy": policy,
            "instruction": "summarize the day",
        },
    )
    mgr.send_message(agent["id"], "hello", mode="immediate")

    executor = AgentExecutor(manager=mgr, event_bus=EventBus())
    executor.set_system(
        FakeSystem(engine=FakeEngine([{"content": "ok"}]), config=config)
    )
    try:
        executor.execute_tick(agent["id"])
    finally:
        mgr.close()


def test_flag_off_offers_only_the_configured_model(tmp_path, registered) -> None:
    config = JarvisConfig()
    config.learning.routing.candidates = [SMALL, LARGE]

    _tick(tmp_path, config)

    assert _RecordingPolicy.offered == [[SMALL]]
    assert _ModelRecordingAgent.models == [SMALL]


def test_flag_on_offers_every_candidate_and_applies_the_choice(
    tmp_path, registered
) -> None:
    config = JarvisConfig()
    config.learning.routing.enabled = True
    config.learning.routing.candidates = [SMALL, LARGE]

    _tick(tmp_path, config)

    assert _RecordingPolicy.offered == [[SMALL, LARGE]]
    # The policy picked the last candidate, and the tick ran on it.
    assert _ModelRecordingAgent.models == [LARGE]


def test_a_failing_policy_keeps_the_configured_model(
    tmp_path, registered, caplog
) -> None:
    class _BrokenPolicy:
        def __init__(self, **kwargs) -> None:
            raise RuntimeError("no such policy backend")

    RouterPolicyRegistry.register_value("broken", _BrokenPolicy)
    config = JarvisConfig()
    config.learning.routing.enabled = True

    with caplog.at_level("WARNING"):
        _tick(tmp_path, config, policy="broken")

    assert _ModelRecordingAgent.models == [SMALL]
    assert "no such policy backend" in caplog.text
