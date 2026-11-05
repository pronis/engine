"""``think=False`` reaches each engine in the form that engine accepts."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock

import httpx

from openjarvis.core.types import Message, Role
from openjarvis.engine.cloud import CloudEngine
from openjarvis.engine.litellm import LiteLLMEngine
from openjarvis.engine.nim import NIMEngine
from openjarvis.engine.openai_compat_engines import VLLMEngine

_HI = [Message(role=Role.USER, content="hi")]
_REPLY = {"choices": [{"message": {"content": "ok"}}]}


def _sent_by(engine) -> dict:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=_REPLY)

    engine._client.close()
    engine._client = httpx.Client(
        base_url="http://testhost:8000", transport=httpx.MockTransport(handler)
    )
    try:
        engine.generate(_HI, model="m", think=False)
    finally:
        engine.close()
    return seen


def test_openai_compat_sends_the_template_kwarg() -> None:
    sent = _sent_by(VLLMEngine(host="http://testhost:8000"))
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert "think" not in sent


def test_nim_drops_it() -> None:
    sent = _sent_by(NIMEngine(host="http://testhost:8000"))
    assert sent["model"] == "m"
    assert "think" not in sent
    assert "chat_template_kwargs" not in sent


def _usage() -> SimpleNamespace:
    return SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2)


def _choice() -> SimpleNamespace:
    return SimpleNamespace(
        message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop"
    )


def test_cloud_drops_it(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = mock.MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[_choice()], usage=_usage(), model="gpt-4o"
    )
    engine = CloudEngine()
    engine._openai_client = client
    engine.generate(_HI, model="gpt-4o", think=False)
    sent = client.chat.completions.create.call_args.kwargs
    assert sent["model"] == "gpt-4o"
    assert "think" not in sent


def test_litellm_drops_it() -> None:
    fake = mock.MagicMock()
    fake.completion.return_value = SimpleNamespace(
        choices=[_choice()], usage=_usage(), model="m"
    )
    fake.completion_cost.return_value = 0.0
    with mock.patch.dict("sys.modules", {"litellm": fake}):
        LiteLLMEngine().generate(_HI, model="m", think=False)
    sent = fake.completion.call_args.kwargs
    assert sent["model"] == "m"
    assert "think" not in sent
