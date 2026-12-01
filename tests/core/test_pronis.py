"""`PRONIS_X` is read before `HAI_X`; `x-pronis-*`, `pronis_*` beside the old."""

from __future__ import annotations

import pytest

from openjarvis.core import pronis


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for key in ("HAI_PRONIS_TEST", "PRONIS_PRONIS_TEST"):
        monkeypatch.delenv(key, raising=False)


def test_env_reads_only_the_old_name(monkeypatch):
    monkeypatch.setenv("HAI_PRONIS_TEST", "old")
    assert pronis.env("HAI_PRONIS_TEST") == "old"


def test_env_reads_only_the_new_name(monkeypatch):
    monkeypatch.setenv("PRONIS_PRONIS_TEST", "new")
    assert pronis.env("HAI_PRONIS_TEST") == "new"
    assert pronis.env("PRONIS_PRONIS_TEST") == "new"


def test_env_prefers_the_new_name_when_both_are_set(monkeypatch):
    monkeypatch.setenv("HAI_PRONIS_TEST", "old")
    monkeypatch.setenv("PRONIS_PRONIS_TEST", "new")
    assert pronis.env("HAI_PRONIS_TEST") == "new"


def test_env_default_and_an_empty_new_value(monkeypatch):
    assert pronis.env("HAI_PRONIS_TEST") is None
    assert pronis.env("HAI_PRONIS_TEST", "d") == "d"
    monkeypatch.setenv("HAI_PRONIS_TEST", "old")
    monkeypatch.setenv("PRONIS_PRONIS_TEST", "")
    assert pronis.env("HAI_PRONIS_TEST") == ""


def test_header_and_wire_field_take_both_spellings_new_first():
    assert pronis.header({"x-hai-talk": "o"}, "x-hai-talk") == "o"
    assert pronis.header({"x-pronis-talk": "n"}, "x-hai-talk") == "n"
    assert pronis.header({"x-pronis-talk": "n", "x-hai-talk": "o"}, "x-hai-talk") == "n"
    assert pronis.header({}, "x-hai-talk") == ""
    assert pronis.wire_field({"hai_own": 1}, "hai_own") == 1
    assert pronis.wire_field({"pronis_own": 2, "hai_own": 1}, "hai_own") == 2
    assert pronis.wire_field({}, "hai_own") is None
