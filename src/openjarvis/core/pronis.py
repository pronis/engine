"""`PRONIS_*` environment variables and the `~/.config/pronis`-style box folders.

The composition is named Pronis. Callers ask for the variable by its full name
(`PRONIS_X`), so a setting is read in one place.
"""

from __future__ import annotations

import os
from pathlib import Path


def env(name: str, default: str | None = None) -> str | None:
    """`os.environ[name]` if set (an empty value counts as set), else `default`."""
    return os.environ.get(name, default)


_BASES = {
    "config": (".config",),
    "state": (".local", "state"),
    "share": (".local", "share"),
    "cache": (".cache",),
}


def home(kind: str) -> Path:
    """The box folder for `kind`: `<base>/pronis`.

    The engine spells these folders without XDG variables, so this does too.
    """
    if kind not in _BASES:
        raise ValueError(f"unknown box folder kind {kind!r}; one of {sorted(_BASES)}")
    return Path.home().joinpath(*_BASES[kind]) / "pronis"
