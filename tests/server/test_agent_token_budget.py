"""The app asks each chat for its own answer budget (``max_tokens``, 4096 by default).

The agent routes overrode only the model, so every turn ran on the config's 1024: a
reasoning model spent that before writing, and a long answer arrived cut off or empty.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.server.models import ChatCompletionRequest, ChatMessage  # noqa: E402
from openjarvis.server.routes import _handle_agent  # noqa: E402
from openjarvis.server.stream_bridge import AgentStreamBridge  # noqa: E402


class _Agent:
    def __init__(self, max_tokens: int) -> None:
        self._model = "m"
        self._max_tokens = max_tokens
        self.seen: list[int] = []

    def run(self, input_text: str, context=None) -> AgentResult:
        self.seen.append(self._max_tokens)
        return AgentResult(content="ok", turns=1)


def _request(max_tokens: int | None) -> ChatCompletionRequest:
    extra = {} if max_tokens is None else {"max_tokens": max_tokens}
    return ChatCompletionRequest(
        model="m", messages=[ChatMessage(role="user", content="hi")], **extra
    )


@pytest.mark.parametrize(
    ("configured", "asked", "used"),
    [
        (1024, 4096, 4096),  # the app's default raises the turn's budget
        (2048, None, 2048),  # a client that sets nothing keeps the box's own
        (8192, 4096, 8192),  # a request never lowers it
    ],
)
def test_the_turn_runs_on_the_larger_budget_and_the_agent_keeps_its_own(
    configured, asked, used
):
    agent = _Agent(configured)
    _handle_agent(agent, "m", _request(asked))
    assert agent.seen == [used]
    assert agent._max_tokens == configured


def test_the_streaming_bridge_does_the_same():
    agent = _Agent(1024)
    bridge = AgentStreamBridge(agent, None, "m", _request(4096))
    bridge._run_agent()
    assert agent.seen == [4096]
    assert agent._max_tokens == 1024
