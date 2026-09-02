"""Import external modules named in ``[plugins] modules``.

Every registry in this package fills at import time, so a component defined
outside the package tree — a channel, a memory backend, a tool living in its
own distribution — never reaches ``ChannelRegistry`` / ``MemoryRegistry`` /
``ToolRegistry`` unless something imports its module. Nothing in ``src/``
imports an external module, so this config list is that hook.

A failing import is recorded as a startup warning and never raised: one
broken plugin must not take the system down. ``jarvis doctor`` reads the
record back.
"""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Iterable, List, Tuple

logger = logging.getLogger(__name__)

# module name -> "" when imported, else the failure message.  Insertion
# ordered, so ``loaded_plugins()`` reports the configured order.
_attempted: dict[str, str] = {}
_lock = threading.Lock()


def load_plugins(modules: Iterable[str]) -> List[str]:
    """Import each module in *modules* once, returning startup warnings.

    Import errors are collected, not raised. A module already attempted in
    this process is not retried, so a repeated build neither re-imports nor
    duplicates its warning.
    """
    warnings: List[str] = []
    for name in modules or ():
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        with _lock:
            if name in _attempted:
                error = _attempted[name]
            else:
                try:
                    importlib.import_module(name)
                except Exception as exc:  # noqa: BLE001 -- reported, never fatal
                    error = f"Plugin module {name!r} failed to import: {exc}"
                    logger.warning("%s", error)
                else:
                    error = ""
                    logger.info("Loaded plugin module %r", name)
                _attempted[name] = error
        if error:
            warnings.append(error)
    return warnings


def loaded_plugins() -> Tuple[str, ...]:
    """Names of the plugin modules imported successfully so far."""
    with _lock:
        return tuple(name for name, error in _attempted.items() if not error)


def plugin_warnings() -> Tuple[str, ...]:
    """Startup warnings for plugin modules that failed to import."""
    with _lock:
        return tuple(error for error in _attempted.values() if error)


def reset_plugins() -> None:
    """Forget every load attempt (tests only)."""
    with _lock:
        _attempted.clear()
