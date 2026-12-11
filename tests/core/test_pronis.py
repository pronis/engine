"""`PRONIS_X` variables and the `pronis` box folders; the old spellings are ignored."""

from __future__ import annotations

import pathlib

import pytest

from openjarvis.core import pronis


def test_env_reads_the_name_it_is_asked_for(monkeypatch):
    monkeypatch.delenv("PRONIS_ENV_TEST", raising=False)
    assert pronis.env("PRONIS_ENV_TEST") is None
    assert pronis.env("PRONIS_ENV_TEST", "d") == "d"
    monkeypatch.setenv("PRONIS_ENV_TEST", "new")
    assert pronis.env("PRONIS_ENV_TEST") == "new"
    monkeypatch.setenv("PRONIS_ENV_TEST", "")
    assert pronis.env("PRONIS_ENV_TEST", "d") == ""


def test_env_ignores_the_old_spelling(monkeypatch):
    monkeypatch.delenv("PRONIS_ENV_TEST", raising=False)
    monkeypatch.setenv("H" + "AI_ENV_TEST", "old")
    assert pronis.env("PRONIS_ENV_TEST") is None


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
def test_home_is_the_pronis_folder_whatever_exists(box, kind):
    base = box / BASES[kind]
    assert pronis.home(kind) == base / "pronis"
    (base / ("h" + "ai")).mkdir(parents=True)
    assert pronis.home(kind) == base / "pronis"


def test_home_bad_kind_raises(box):
    with pytest.raises(ValueError):
        pronis.home("data")
