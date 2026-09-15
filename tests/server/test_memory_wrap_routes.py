"""``POST /v1/memory/wrap/*``: an anneal wrap landed through the engine's server."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core.registry import MemoryRegistry  # noqa: E402
from openjarvis.server.api_routes import memory_router  # noqa: E402

WRAPPER = "scheduler"
TOKEN = "0" * 32


class FakeAnneal:
    def __init__(self):
        self.calls = []

    def prepare_wrap(self):
        self.calls.append(("prepare_wrap",))
        return {"ready": True, "package": "compress this", "wrap_token": TOKEN}

    def save_continuity(self, text, wrap_token):
        self.calls.append(("save_continuity", text, wrap_token))
        if "## Context" not in text:
            raise RuntimeError(
                "anneal MCP tool 'save_continuity' failed: "
                "Error: Continuity must contain all sections"
            )
        return "Continuity saved."

    def wrap_cancel(self, wrap_token):
        self.calls.append(("wrap_cancel", wrap_token))
        return "Wrap cancelled."


@pytest.fixture
def anneal():
    backend = FakeAnneal()
    MemoryRegistry.register_value("anneal", lambda **_: backend)
    return backend


def _as(principal, wrappers=(WRAPPER,)) -> TestClient:
    app = FastAPI()
    app.include_router(memory_router)
    app.state.config = SimpleNamespace(
        security=SimpleNamespace(memory_wrap_principals=list(wrappers))
    )

    @app.middleware("http")
    async def _principal(request, call_next):
        if principal:
            request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


@pytest.mark.parametrize(
    "principal, wrappers",
    [
        (None, (WRAPPER,)),
        ("cockpit", (WRAPPER,)),
        (WRAPPER, ()),
    ],
)
def test_only_a_named_principal_may_touch_the_wrap(anneal, principal, wrappers):
    client = _as(principal, wrappers)
    assert client.post("/v1/memory/wrap/prepare").status_code == 403
    assert (
        client.post(
            "/v1/memory/wrap/save", json={"text": "x", "wrap_token": TOKEN}
        ).status_code
        == 403
    )
    assert (
        client.post("/v1/memory/wrap/cancel", json={"wrap_token": TOKEN}).status_code
        == 403
    )
    assert anneal.calls == []


def test_no_anneal_backend_is_a_503():
    assert _as(WRAPPER).post("/v1/memory/wrap/prepare").status_code == 503


def test_a_named_principal_lands_a_wrap(anneal):
    client = _as(WRAPPER)
    opened = client.post("/v1/memory/wrap/prepare")
    saved = client.post(
        "/v1/memory/wrap/save", json={"text": "## Context\nx", "wrap_token": TOKEN}
    )
    cancelled = client.post("/v1/memory/wrap/cancel", json={"wrap_token": TOKEN})
    assert opened.json() == {
        "ready": True,
        "package": "compress this",
        "wrap_token": TOKEN,
    }
    assert saved.json() == {"detail": "Continuity saved."}
    assert cancelled.json() == {"detail": "Wrap cancelled."}
    assert anneal.calls == [
        ("prepare_wrap",),
        ("save_continuity", "## Context\nx", TOKEN),
        ("wrap_cancel", TOKEN),
    ]


def test_anneal_refusing_a_save_reaches_the_caller_with_its_reason(anneal):  # noqa: ARG001
    response = _as(WRAPPER).post(
        "/v1/memory/wrap/save", json={"text": "no sections", "wrap_token": TOKEN}
    )
    assert response.status_code == 502
    assert "must contain all sections" in response.json()["detail"]
