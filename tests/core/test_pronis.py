"""`PRONIS_X` is read before `HAI_X`; `x-pronis-*`, `pronis_*` beside the old."""

from __future__ import annotations

import pathlib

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


BASES = {
    "config": ".config",
    "state": ".local/state",
    "share": ".local/share",
    "cache": ".cache",
}


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


@pytest.mark.parametrize("kind", BASES)
def test_home_neither_folder_gives_hai(box, kind):
    assert pronis.home(kind) == box / BASES[kind] / "hai"


@pytest.mark.parametrize("kind", BASES)
def test_home_only_hai_gives_hai(box, kind):
    (box / BASES[kind] / "hai").mkdir(parents=True)
    assert pronis.home(kind) == box / BASES[kind] / "hai"


@pytest.mark.parametrize("kind", BASES)
def test_home_pronis_real_hai_link_gives_pronis(box, kind):
    base = box / BASES[kind]
    (base / "pronis").mkdir(parents=True)
    (base / "hai").symlink_to(base / "pronis")
    assert pronis.home(kind) == base / "pronis"


@pytest.mark.parametrize("kind", BASES)
def test_home_both_real_gives_pronis(box, kind):
    base = box / BASES[kind]
    (base / "pronis").mkdir(parents=True)
    (base / "hai").mkdir()
    assert pronis.home(kind) == base / "pronis"


def test_home_pronis_link_to_a_folder_gives_pronis(box):
    base = box / ".config"
    (base / "elsewhere").mkdir(parents=True)
    (base / "pronis").symlink_to(base / "elsewhere")
    assert pronis.home("config") == base / "pronis"


def test_home_bad_kind_raises(box):
    with pytest.raises(ValueError):
        pronis.home("data")
