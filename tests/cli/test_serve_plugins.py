"""Regression: ``jarvis serve`` must import ``[plugins] modules`` at startup.

Registries (channels, memory backends, tools) fill at import time, and nothing
in ``src/`` imports an external module — ``[plugins] modules`` is the one
config hook that does. ``SystemBuilder.build()`` and ``doctor`` both call
``load_plugins`` before touching a registry; ``serve`` never did, so a channel
or tool shipped in its own module was silently invisible on the HTTP path
while ``doctor`` reported it loaded (doctor imports it itself to check).

This test writes a real module on ``sys.path`` that sets a module-level flag
when imported, points ``config.plugins.modules`` at it plus a name that
doesn't exist, and asserts ``serve`` imports the first (flag set, proving the
import happened during ``serve()`` and not before) and reports the second as
a startup warning instead of crashing.
"""

from __future__ import annotations

import importlib
import sys
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.system.plugins import reset_plugins

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")

# ``openjarvis.cli.serve`` as a package attribute resolves to the click
# *command* (re-exported); grab the real module to monkeypatch its globals.
serve_mod = importlib.import_module("openjarvis.cli.serve")

_PLUGIN_MODULE_NAME = "_serve_plugin_flag_probe"
_MISSING_MODULE_NAME = "_serve_plugin_flag_probe_missing"


def _fake_engine() -> MagicMock:
    engine = MagicMock()
    engine.list_models.return_value = ["test-model"]
    engine.health.return_value = True
    engine.name = "mock"
    engine.engine_id = "mock"
    return engine


@pytest.fixture
def plugin_flag_module(tmp_path, monkeypatch):
    """Write a module that sets LOADED=True on import; undo on teardown."""
    (tmp_path / f"{_PLUGIN_MODULE_NAME}.py").write_text("LOADED = True\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    reset_plugins()
    sys.modules.pop(_PLUGIN_MODULE_NAME, None)
    try:
        yield _PLUGIN_MODULE_NAME
    finally:
        reset_plugins()
        sys.modules.pop(_PLUGIN_MODULE_NAME, None)


def test_serve_loads_configured_plugin_modules(monkeypatch, plugin_flag_module):
    """serve() must call load_plugins so [plugins] modules registers before
    channel/tool resolution, and must report a missing module as a warning
    rather than letting the import error crash startup."""
    from openjarvis.core.config import JarvisConfig

    module_name = plugin_flag_module
    assert module_name not in sys.modules, "fixture leaked a prior import"

    config = JarvisConfig()
    config.server.host = "127.0.0.1"
    config.server.port = 8123
    config.intelligence.default_model = "test-model"
    config.plugins.modules = [module_name, _MISSING_MODULE_NAME]
    config.telemetry.enabled = False
    config.agent_manager.enabled = False
    config.sessions.enabled = False
    config.channel.enabled = False
    config.skills.enabled = False
    config.agent.context_from_memory = False

    engine = _fake_engine()
    monkeypatch.setattr(serve_mod, "load_config", lambda *a, **k: config)
    monkeypatch.setattr(serve_mod, "get_engine", lambda *a, **k: ("mock", engine))
    monkeypatch.setattr(serve_mod, "discover_engines", lambda *a, **k: {})
    monkeypatch.setattr(serve_mod, "discover_models", lambda *a, **k: {})

    sec = MagicMock()
    sec.engine = engine
    sec.capability_policy = None
    sec.audit_logger = None
    monkeypatch.setattr("openjarvis.security.setup_security", lambda *a, **k: sec)

    with (
        patch("openjarvis.server.app.create_app", return_value=MagicMock(name="app")),
        patch("openjarvis.server.daemon.run_server", lambda *a, **k: None),
    ):
        result = CliRunner().invoke(cli, ["serve"], catch_exceptions=False)

    assert result.exit_code == 0, result.output
    assert getattr(sys.modules.get(module_name), "LOADED", False) is True, (
        "serve did not import the configured plugin module; "
        f"output:\n{result.output}"
    )
    assert _MISSING_MODULE_NAME in result.output, (
        "serve did not report the missing plugin module as a startup warning; "
        f"output:\n{result.output}"
    )
