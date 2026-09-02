"""Which models a router policy may choose between, and for which skill.

``RouterPolicy.select_model`` can only ever return a model it was offered, so
the candidate list decides whether routing is a real choice. The list comes
from ``[learning.routing] candidates``, from the JSON ``llmfit recommend
--json`` writes, or — failing both — from the models the config already names.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterable, List

LOGGER = logging.getLogger(__name__)

# Skill tiers, smallest first. A tier the table does not know is ignored.
_SMALL_TIERS = frozenset({"small", "fast", "cheap", "light"})
_LARGE_TIERS = frozenset({"large", "big", "deep", "heavy"})


def parse_llmfit_models(data: Any) -> List[str]:
    """Extract model names from ``llmfit recommend --json`` output.

    Accepts the raw JSON text, the decoded envelope (``{"models": [...]}``),
    or a bare list of rows. Rows are kept in the order llmfit ranked them and
    a row without a ``name`` is skipped.
    """
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data)
        except (TypeError, ValueError) as exc:
            LOGGER.warning("Unparseable llmfit JSON: %s", exc)
            return []

    rows: Iterable[Any]
    if isinstance(data, dict):
        rows = data.get("models") or []
    elif isinstance(data, list):
        rows = data
    else:
        return []

    names: List[str] = []
    for row in rows:
        name = row.get("name") if isinstance(row, dict) else row
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def _from_file(path: str) -> List[str]:
    try:
        return parse_llmfit_models(Path(path).expanduser().read_text(encoding="utf-8"))
    except OSError as exc:
        LOGGER.warning("Router candidate file %s unreadable: %s", path, exc)
        return []


def candidate_models(config: Any, *, current: str = "") -> List[str]:
    """Return the models a router policy may choose from, *current* first.

    Returns ``[current]`` when ``[learning.routing] enabled`` is off, which is
    the list the agent tick offered before this became configurable.
    """
    routing = getattr(getattr(config, "learning", None), "routing", None)
    if routing is None or not getattr(routing, "enabled", False):
        return [current] if current else []

    names: List[str] = [current] if current else []
    configured = list(getattr(routing, "candidates", []) or [])
    if not configured and getattr(routing, "candidates_file", ""):
        configured = _from_file(routing.candidates_file)
    if not configured:
        configured = _models_named_by_config(config)

    for name in configured:
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def _models_named_by_config(config: Any) -> List[str]:
    """Fall back to every model the intelligence section already names."""
    intelligence = getattr(config, "intelligence", None)
    if intelligence is None:
        return []
    return [
        getattr(intelligence, attr, "")
        for attr in (
            "default_model",
            "model_chat",
            "model_short",
            "model_long",
            "model_code",
            "fallback_model",
        )
    ]


def resolve_skill_model(
    manifest: Any, available: List[str], *, default: str = ""
) -> str:
    """Resolve a skill's model binding against *available*.

    An explicit ``model:`` wins outright, even when it is not a candidate —
    the skill author named it. A ``tier:`` picks the smallest or largest
    candidate by parameter count. Neither set, or an unknown tier: *default*.
    """
    explicit = (getattr(manifest, "model", "") or "").strip()
    if explicit:
        return explicit

    tier = (getattr(manifest, "tier", "") or "").strip().lower()
    if not tier or not available:
        return default

    from openjarvis.learning.routing.router import _largest_model, _smallest_model

    if tier in _SMALL_TIERS:
        return _smallest_model(available) or default
    if tier in _LARGE_TIERS:
        return _largest_model(available) or default
    return default


__all__ = ["candidate_models", "parse_llmfit_models", "resolve_skill_model"]
