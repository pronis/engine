"""`PRONIS_*`, `x-pronis-*`, `pronis_*` names, read beside `HAI_*`, `x-hai-*`, `hai_*`.

The composition is being renamed Pronis. A box on an older commit, a friend's box
and a guest app still send and set the old names, so every reader takes the new
spelling first and the old one second (plan
`docs/plans/2026-11-30-fosdem-and-going-public.md`, chunk 8.0; the old names go
in 8.7). One copy of the mechanism: callers ask by the old name and this module
adds the new one.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path


def env(name: str, default: str | None = None) -> str | None:
    """`PRONIS_X` if set, else `HAI_X`, else `default`.

    `name` is the old `HAI_X`; `PRONIS_X` is also accepted. A variable set to ""
    counts as set, as with `os.environ.get`.
    """
    prefix = "PRONIS_" if name.startswith("PRONIS_") else "HAI_"
    suffix = name.removeprefix(prefix)
    for key in (f"PRONIS_{suffix}", f"HAI_{suffix}"):
        if key in os.environ:
            return os.environ[key]
    return default


def header(headers: Mapping[str, str], name: str, default: str = "") -> str:
    """Header `name` (spelled `x-hai-<x>`) or its `x-pronis-<x>` twin, which wins."""
    new = "x-pronis-" + name[len("x-hai-"):] if name.startswith("x-hai-") else name
    return headers.get(new) or headers.get(name) or default


def wire_field(row: Mapping[str, object], name: str) -> object:
    """`row["pronis_<x>"]` else `row["hai_<x>"]` (`name` is `hai_<x>`), else None."""
    new = row.get("pronis_" + name.removeprefix("hai_"))
    return row.get(name) if new is None else new


_BASES = {
    "config": (".config",),
    "state": (".local", "state"),
    "share": (".local", "share"),
    "cache": (".cache",),
}


def home(kind: str) -> Path:
    """The box folder for `kind`: `<base>/pronis` if it exists, else `<base>/hai`.

    A box moves `hai` to `pronis` (leaving a link) on its own schedule, so the
    folder is looked up on every call. The engine spells these folders without
    XDG variables, so this does too.
    """
    if kind not in _BASES:
        raise ValueError(f"unknown box folder kind {kind!r}; one of {sorted(_BASES)}")
    base = Path.home().joinpath(*_BASES[kind])
    new = base / "pronis"
    return new if new.exists() else base / "hai"
