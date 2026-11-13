"""Startup waits for a pinned engine that is still loading."""

from __future__ import annotations

import importlib
import itertools

# The module, not the click command that openjarvis.cli re-exports under the same name.
serve_mod = importlib.import_module("openjarvis.cli.serve")


def _fake_get_engine(answers):
    calls = []

    def get_engine(config, engine_key, model=None):
        calls.append(engine_key)
        return answers[min(len(calls), len(answers)) - 1]

    return get_engine, calls


def test_a_pinned_engine_that_answers_late_is_waited_for(monkeypatch):
    get_engine, calls = _fake_get_engine([None, None, ("llamacpp", "engine")])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)
    monkeypatch.setattr(serve_mod.time, "sleep", lambda s: None)

    assert serve_mod._resolve_engine(None, "llamacpp", "m") == ("llamacpp", "engine")
    assert len(calls) == 3


def test_an_unpinned_engine_is_not_waited_for(monkeypatch):
    get_engine, calls = _fake_get_engine([None, ("ollama", "engine")])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)
    monkeypatch.setattr(serve_mod.time, "sleep", lambda s: None)

    assert serve_mod._resolve_engine(None, None, "m") is None
    assert len(calls) == 1


def test_a_pinned_engine_that_never_answers_gives_up(monkeypatch):
    get_engine, calls = _fake_get_engine([None])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)
    monkeypatch.setattr(serve_mod.time, "sleep", lambda s: None)
    clock = itertools.count(0.0, 10.0)
    monkeypatch.setattr(serve_mod.time, "monotonic", lambda: next(clock))

    assert serve_mod._resolve_engine(None, "llamacpp", "m", wait_s=60.0) is None
    assert 2 <= len(calls) <= 8


def test_a_pinned_engine_that_is_down_starts_unprobed_when_allowed(monkeypatch):
    # The guest app's model is the owner's computer: switched off, the app still opens.
    get_engine, calls = _fake_get_engine([None])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)
    monkeypatch.setattr(serve_mod, "_make_engine", lambda key, cfg: f"unprobed {key}")

    def no_wait(seconds):
        raise AssertionError("waited for the engine")

    monkeypatch.setattr(serve_mod.time, "sleep", no_wait)

    assert serve_mod._resolve_engine(None, "lmstudio", "m", allow_down=True) == (
        "lmstudio",
        "unprobed lmstudio",
    )
    assert calls == ["lmstudio"]


def test_allowing_a_down_engine_still_uses_one_that_answers(monkeypatch):
    get_engine, _ = _fake_get_engine([("lmstudio", "probed")])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)

    resolved = serve_mod._resolve_engine(None, "lmstudio", "m", allow_down=True)
    assert resolved == ("lmstudio", "probed")


def test_allowing_a_down_engine_needs_a_pinned_one(monkeypatch):
    get_engine, _ = _fake_get_engine([None])
    monkeypatch.setattr(serve_mod, "get_engine", get_engine)
    monkeypatch.setattr(serve_mod.time, "sleep", lambda s: None)

    assert serve_mod._resolve_engine(None, None, "m", allow_down=True) is None
