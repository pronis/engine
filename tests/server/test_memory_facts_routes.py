"""``/v1/memory/facts``: the person sees and deletes what the engine remembers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.memory.store import LocalFactStore  # noqa: E402
from openjarvis.server.api_routes import memory_router  # noqa: E402


@pytest.fixture
def facts_path(tmp_path):
    store = LocalFactStore(tmp_path / "memory_facts.jsonl")
    for text in ("Likes tea.", "Lives in Ghent.", "Works nights."):
        store.add(text, source="remember")
    return tmp_path / "memory_facts.jsonl"


def _client(facts_path, *, principal=None, writers=(), enabled=True) -> TestClient:
    app = FastAPI()
    app.include_router(memory_router)
    app.state.config = SimpleNamespace(
        memory=SimpleNamespace(
            enabled=enabled, backend="local", facts_path=str(facts_path), max_facts=1000
        ),
        security=SimpleNamespace(memory_write_principals=list(writers)),
    )

    @app.middleware("http")
    async def _principal(request, call_next):
        if principal:
            request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


def test_lists_the_facts_oldest_first_with_the_switch(facts_path):
    body = _client(facts_path, enabled=False).get("/v1/memory/facts").json()
    assert body["enabled"] is False
    assert [f["text"] for f in body["facts"]] == [
        "Likes tea.",
        "Lives in Ghent.",
        "Works nights.",
    ]
    assert [f["index"] for f in body["facts"]] == [0, 1, 2]
    assert body["facts"][0]["source"] == "remember"


def test_forgets_one_fact_only_when_its_text_still_matches(facts_path):
    client = _client(facts_path)
    forget = "/v1/memory/facts/forget"
    stale = client.post(forget, json={"index": 1, "text": "Likes tea."})
    assert stale.status_code == 409
    done = client.post(forget, json={"index": 1, "text": "Lives in Ghent."})
    assert done.status_code == 200
    texts = [f.text for f in LocalFactStore(facts_path).list()]
    assert texts == ["Likes tea.", "Works nights."]


def test_forgets_everything(facts_path):
    response = _client(facts_path).post("/v1/memory/facts/clear")
    assert response.json() == {"removed": 3}
    assert LocalFactStore(facts_path).list() == []


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("get", "/v1/memory/facts", None),
        ("post", "/v1/memory/facts/forget", {"index": 0, "text": "Likes tea."}),
        ("post", "/v1/memory/facts/clear", None),
    ],
)
def test_a_caller_the_write_list_leaves_out_is_refused(facts_path, method, path, body):
    client = _client(facts_path, principal="evals", writers=("surface",))
    response = getattr(client, method)(path, **({"json": body} if body else {}))
    assert response.status_code == 403
    assert len(LocalFactStore(facts_path).list()) == 3
