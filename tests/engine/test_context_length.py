"""A model's window, as its server lists it (`context_length` on `/v1/models`,
OpenRouter's field): long pasted documents are read by it (long_input.sized)."""

from __future__ import annotations

import httpx
import respx

from openjarvis.core.events import EventBus
from openjarvis.engine.multi import MultiEngine
from openjarvis.engine.openai_compat_engines import LemonadeEngine
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

MODELS = "http://testhost:13305/v1/models"
ROWS = {"data": [{"id": "big", "context_length": 131072}, {"id": "plain"}]}


@respx.mock
def test_the_window_is_read_from_the_model_list_and_asked_once():
    listing = respx.get(MODELS).mock(return_value=httpx.Response(200, json=ROWS))
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        assert engine.context_length("big") == 131072
        assert engine.context_length("big") == 131072
        assert listing.call_count == 1
        assert engine.context_length("plain") is None
    finally:
        engine.close()


@respx.mock
def test_an_unreachable_server_means_an_unknown_window():
    respx.get(MODELS).mock(side_effect=httpx.ConnectError("down"))
    engine = LemonadeEngine(host="http://testhost:13305")
    try:
        assert engine.context_length("big") is None
    finally:
        engine.close()


class Inner:
    engine_id = "inner"

    def list_models(self):
        return ["big"]

    def context_length(self, model):
        return 131072 if model == "big" else None


def test_every_wrapper_passes_the_window_through():
    wrapped = [
        InstrumentedEngine(Inner(), EventBus()),
        GuardrailsEngine(Inner(), scanners=[]),
        MultiEngine([("inner", Inner())]),
    ]
    assert [w.context_length("big") for w in wrapped] == [131072] * 3
    assert [w.context_length("other") for w in wrapped] == [None] * 3
