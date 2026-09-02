"""``[plugins] modules`` — the one hook an out-of-tree component registers through.

Registries fill at import time and nothing in ``src/`` imports an external
module, so a channel/backend/tool shipped in its own distribution is invisible
to the builder until its module is named here.
"""

from __future__ import annotations

import sys
import textwrap
from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import ChannelRegistry, MemoryRegistry, ToolRegistry
from openjarvis.system.builder import SystemBuilder
from openjarvis.system.plugins import (
    load_plugins,
    loaded_plugins,
    plugin_warnings,
    reset_plugins,
)

PLUGIN_SOURCE = textwrap.dedent(
    '''
    """Stand-in for a sidecar distribution registering its own components."""

    from openjarvis.channels._stubs import BaseChannel
    from openjarvis.core.registry import (
        ChannelRegistry,
        MemoryRegistry,
        ToolRegistry,
    )
    from openjarvis.tools._stubs import BaseTool, ToolResult, ToolSpec
    from openjarvis.tools.storage._stubs import MemoryBackend


    @ChannelRegistry.register("plugin_senses")
    class SensesChannel(BaseChannel):
        channel_id = "plugin_senses"

        def __init__(self, bus=None, **kwargs):
            self.bus = bus

        def connect(self): pass
        def disconnect(self): pass
        def send(self, channel, content, **kwargs): return True
        def list_channels(self): return []
        def on_message(self, handler): pass
        def status(self): return {"connected": False}


    @MemoryRegistry.register("plugin_store")
    class SensesMemory(MemoryBackend):
        def __init__(self, db_path=""):
            self.db_path = db_path

        def store(self, *args, **kwargs): return ""
        def retrieve(self, *args, **kwargs): return None
        def delete(self, *args, **kwargs): return False
        def clear(self, *args, **kwargs): return 0


    @ToolRegistry.register("plugin_probe")
    class ProbeTool(BaseTool):
        tool_id = "plugin_probe"

        @property
        def spec(self):
            return ToolSpec(name="plugin_probe", description="Plugin tool.")

        def execute(self, **params):
            return ToolResult(success=True, output="probed")
    '''
)


def _fake_engine() -> MagicMock:
    engine = MagicMock(spec=["health", "can_serve", "generate", "list_models", "close"])
    engine.health.return_value = True
    engine.list_models.return_value = ["stub-model"]
    return engine


def _build(config: JarvisConfig):
    return (
        SystemBuilder(config)
        .engine_instance(_fake_engine(), key="endpoint")
        .model("stub-model")
        .telemetry(False)
        .traces(False)
        .speech(False)
        .build()
    )


@pytest.fixture
def plugin_module(tmp_path, monkeypatch):
    """Write a plugin module on sys.path and undo every registration after."""
    name = "openjarvis_test_plugin"
    (tmp_path / f"{name}.py").write_text(PLUGIN_SOURCE)
    monkeypatch.syspath_prepend(str(tmp_path))
    reset_plugins()
    try:
        yield name
    finally:
        reset_plugins()
        sys.modules.pop(name, None)
        for registry, key in (
            (ChannelRegistry, "plugin_senses"),
            (MemoryRegistry, "plugin_store"),
            (ToolRegistry, "plugin_probe"),
        ):
            registry._entries().pop(key, None)


def test_plugin_components_are_creatable_by_key(plugin_module, tmp_path):
    config = JarvisConfig()
    config.plugins.modules = [plugin_module]
    config.channel.enabled = True
    config.channel.default_channel = "plugin_senses"
    config.memory.default_backend = "plugin_store"
    config.tools.enabled = ["plugin_probe"]
    config.skills.enabled = False

    system = _build(config)
    try:
        assert system.channel_backend.channel_id == "plugin_senses"
        assert isinstance(system.memory_backend.db_path, str)
        assert [t.spec.name for t in system.tools] == ["plugin_probe"]
    finally:
        system.close()

    assert plugin_module in loaded_plugins()
    assert plugin_warnings() == ()


def test_misspelled_module_boots_with_a_warning(plugin_module, caplog):
    config = JarvisConfig()
    config.plugins.modules = ["openjarvis_test_plugn"]
    config.skills.enabled = False

    with caplog.at_level("WARNING"):
        system = _build(config)
    try:
        assert system.model == "stub-model"
    finally:
        system.close()

    assert loaded_plugins() == ()
    (warning,) = plugin_warnings()
    assert "openjarvis_test_plugn" in warning
    assert any("openjarvis_test_plugn" in r.getMessage() for r in caplog.records)


def test_no_modules_configured_imports_nothing(plugin_module):
    """Default (empty list) leaves the registries exactly as upstream has them."""
    config = JarvisConfig()
    assert config.plugins.modules == []

    system = _build(config)
    try:
        assert not ChannelRegistry.contains("plugin_senses")
        assert not MemoryRegistry.contains("plugin_store")
    finally:
        system.close()
    assert loaded_plugins() == ()


def test_a_failed_module_is_attempted_once(plugin_module):
    first = load_plugins(["openjarvis_test_plugn"])
    second = load_plugins(["openjarvis_test_plugn"])
    assert first == second
    assert len(plugin_warnings()) == 1


def test_blank_entries_are_ignored(plugin_module):
    assert load_plugins(["", "   ", None]) == []
    assert loaded_plugins() == ()
