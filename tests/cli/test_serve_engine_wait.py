"""Startup waits for a pinned engine that is still loading (hai-os D.66)."""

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
