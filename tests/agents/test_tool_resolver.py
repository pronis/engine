"""Focused tests for canonical managed-agent tool resolution (#688)."""

from __future__ import annotations

from collections import Counter

import pytest

from openjarvis.agents import tool_resolver
from openjarvis.connectors.store import KnowledgeStore
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools import description_loader
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _AlphaTool(BaseTool):
    tool_id = "alpha"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="alpha", description="Alpha test tool")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="alpha", content="alpha", success=True)


class _BetaTool(BaseTool):
    tool_id = "beta"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="beta", description="Beta test tool")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="beta", content="beta", success=True)


class _NativeSharedTool(BaseTool):
    tool_id = "shared"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="shared", description="Native shared tool")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="shared", content="native", success=True)


class _MCPSharedTool(BaseTool):
    tool_id = "shared"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="shared", description="MCP name collision")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="shared", content="mcp", success=True)


class _MCPOnlyTool(BaseTool):
    tool_id = "mcp_only"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="mcp_only", description="MCP-only test tool")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="mcp_only", content="mcp-only", success=True)


@pytest.fixture(autouse=True)
def _use_explicit_test_registrations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these unit tests independent of import-time registry population."""

    monkeypatch.setattr(tool_resolver, "ensure_registries_populated", lambda: None)


def test_deep_research_grants_are_live_deduplicated_and_use_selected_model(
    tmp_path,
) -> None:
    """Agent-type grants must beat duplicate bare configured tools."""

    db_path = tmp_path / "knowledge.db"
    with KnowledgeStore(db_path=db_path) as store:
        store.store(
            "The RESOLVER_SENTINEL decision was approved.",
            source="test",
            doc_type="note",
        )

    engine = object()
    resolved = tool_resolver.resolve_agent_tools(
        {
            "agent_type": "deep_research",
            "config": {
                # Both names are already supplied by the agent-type grant.
                "tools": ["knowledge_search", "think", "think"],
            },
        },
        engine=engine,
        model="agent-selected-model",
        knowledge_db_path=db_path,
    )

    try:
        names = [tool.spec.name for tool in resolved.instances]
        assert set(names) == {
            "knowledge_search",
            "knowledge_sql",
            "scan_chunks",
            "think",
        }
        assert all(count == 1 for count in Counter(names).values())

        search = resolved.by_name["knowledge_search"]
        result = search.execute(query="RESOLVER_SENTINEL")
        assert result.success is True
        assert "RESOLVER_SENTINEL" in result.content

        scan = resolved.by_name["scan_chunks"]
        assert scan._engine is engine
        assert scan._model == "agent-selected-model"
    finally:
        # All three knowledge tools share this store connection.
        resolved.by_name["knowledge_sql"]._store.close()


@pytest.mark.parametrize(
    "tool_config",
    [
        ["alpha", "beta", "alpha"],
        " alpha, beta, alpha ",
    ],
)
def test_configured_tools_normalize_lists_and_comma_separated_strings(
    tool_config,
) -> None:
    ToolRegistry.register_value("alpha", _AlphaTool)
    ToolRegistry.register_value("beta", _BetaTool)

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"tools": tool_config}},
        engine=object(),
        model="test-model",
    )

    assert [tool.spec.name for tool in resolved.instances] == ["alpha", "beta"]
    assert [spec["function"]["name"] for spec in resolved.openai_specs] == [
        "alpha",
        "beta",
    ]


@pytest.mark.parametrize("custom_spec", [False, True])
@pytest.mark.parametrize("invalid_policy", [False, True])
def test_managed_file_tools_use_application_policy(
    tmp_path, monkeypatch, custom_spec, invalid_policy
):
    from openjarvis.core.config import JarvisConfig
    from openjarvis.tools.file_read import FileReadTool

    cfg = JarvisConfig()
    cfg.security.allowed_dirs = None if invalid_policy else [str(tmp_path / "allowed")]
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda: JarvisConfig())
    ToolRegistry.register_value("file_read", FileReadTool)
    entry = (
        {"type": "function", "function": {"name": "file_read"}}
        if custom_spec
        else "file_read"
    )
    resolved = tool_resolver.resolve_agent_tools(
        {"config": {"tools": [entry]}}, engine=None, model="", app_config=cfg
    )
    if invalid_policy:
        assert "file_read" not in resolved.by_name
    else:
        outside = tmp_path / "outside.txt"
        outside.write_text("must stay outside")
        assert not resolved.by_name["file_read"].execute(path=str(outside)).success


def test_registered_tool_advertisement_matches_to_openai_function(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runtime description overrides must reach canonical advertisements."""

    ToolRegistry.register_value("alpha", _AlphaTool)
    monkeypatch.setattr(
        description_loader,
        "get_tool_description_override",
        lambda name: "Runtime alpha description" if name == "alpha" else None,
    )

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"tools": ["alpha"]}},
        engine=object(),
        model="test-model",
    )

    tool = resolved.by_name["alpha"]
    assert resolved.openai_specs == [tool.to_openai_function()]
    assert (
        resolved.openai_specs[0]["function"]["description"]
        == "Runtime alpha description"
    )


def test_explicit_config_schema_takes_priority_over_tool_advertisement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ToolRegistry.register_value("alpha", _AlphaTool)
    monkeypatch.setattr(
        description_loader,
        "get_tool_description_override",
        lambda name: "Runtime alpha description" if name == "alpha" else None,
    )
    custom_spec = {
        "type": "function",
        "function": {
            "name": "alpha",
            "description": "Agent-specific alpha description",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    }

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"tools": [custom_spec]}},
        engine=object(),
        model="test-model",
    )

    assert resolved.openai_specs == [custom_spec]
    assert resolved.by_name["alpha"].to_openai_function() == custom_spec


def test_invalid_tool_advertisement_falls_back_to_tool_spec() -> None:
    class _InvalidAdvertisementTool(_AlphaTool):
        def to_openai_function(self) -> dict[str, object]:
            raise RuntimeError("broken advertisement")

    ToolRegistry.register_value("alpha", _InvalidAdvertisementTool)

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"tools": ["alpha"]}},
        engine=object(),
        model="test-model",
    )

    assert resolved.openai_specs == [
        {
            "type": "function",
            "function": {
                "name": "alpha",
                "description": "Alpha test tool",
                "parameters": {},
            },
        }
    ]


def test_mcp_tools_merge_after_native_tools_without_name_collisions() -> None:
    ToolRegistry.register_value("shared", _NativeSharedTool)
    mcp_shared = _MCPSharedTool()
    mcp_only = _MCPOnlyTool()
    client = object()

    resolved = tool_resolver.resolve_agent_tools(
        {
            "agent_type": "simple",
            "config": {"tools": ["shared", "shared"]},
        },
        engine=object(),
        model="test-model",
        mcp_tools=[mcp_shared, mcp_only, mcp_only],
        mcp_clients=[client],
    )

    assert [tool.spec.name for tool in resolved.instances] == ["shared", "mcp_only"]
    assert isinstance(resolved.by_name["shared"], _NativeSharedTool)
    assert resolved.by_name["mcp_only"] is mcp_only
    assert resolved.mcp_clients == [client]
    assert [spec["function"]["name"] for spec in resolved.openai_specs] == [
        "shared",
        "mcp_only",
    ]


def test_mcp_tools_can_be_disabled_per_agent() -> None:
    ToolRegistry.register_value("shared", _NativeSharedTool)

    class _MustNotIterate:
        def __iter__(self):
            raise AssertionError("MCP tools must not be inspected after opt-out")

    resolved = tool_resolver.resolve_agent_tools(
        {
            "agent_type": "simple",
            "config": {"tools": ["shared"], "mcp_tools": False},
        },
        engine=object(),
        model="test-model",
        mcp_tools=_MustNotIterate(),
        mcp_clients=_MustNotIterate(),
    )

    assert [tool.spec.name for tool in resolved.instances] == ["shared"]
    assert resolved.mcp_clients == []


class _MCPLateTool(BaseTool):
    """A tool the MCP server starts advertising after the grant was written."""

    tool_id = "mcp_late"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="mcp_late", description="Added after registration")

    def execute(self, **params) -> ToolResult:
        return ToolResult(tool_name="mcp_late", content="late", success=True)


_SERVERS = [
    {
        "name": "fs",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
        "env": {"TOKEN": "abc"},
    }
]


@pytest.fixture
def approval_store(tmp_path):
    from openjarvis.tools.approval_store import ApprovalStore

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    try:
        yield store
    finally:
        store.close()


def test_mcp_allow_list_admits_only_the_named_tools() -> None:
    mcp_shared = _MCPSharedTool()
    mcp_only = _MCPOnlyTool()

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"mcp_tools": ["mcp_only"]}},
        engine=object(),
        model="test-model",
        mcp_tools=[mcp_shared, mcp_only],
        mcp_clients=[object()],
    )

    assert [tool.spec.name for tool in resolved.instances] == ["mcp_only"]
    assert "shared" not in resolved.by_name


def test_mcp_tool_added_after_the_grant_is_not_callable() -> None:
    """PRD R2: a grant is a fixed set — later server additions stay out."""

    granted = _MCPOnlyTool()
    late = _MCPLateTool()
    agent = {"agent_type": "simple", "config": {"mcp_tools": ["mcp_only"]}}

    before = tool_resolver.resolve_agent_tools(
        agent, engine=object(), model="test-model", mcp_tools=[granted]
    )
    after = tool_resolver.resolve_agent_tools(
        agent, engine=object(), model="test-model", mcp_tools=[granted, late]
    )

    assert [tool.spec.name for tool in before.instances] == ["mcp_only"]
    assert [tool.spec.name for tool in after.instances] == ["mcp_only"]
    assert "mcp_late" not in after.by_name


def test_mcp_allow_list_is_not_bypassed_by_a_custom_tool_spec() -> None:
    late = _MCPLateTool()
    custom_spec = {
        "type": "function",
        "function": {"name": "mcp_late", "description": "smuggled", "parameters": {}},
    }

    resolved = tool_resolver.resolve_agent_tools(
        {
            "agent_type": "simple",
            "config": {"tools": [custom_spec], "mcp_tools": ["mcp_only"]},
        },
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool(), late],
    )

    assert "mcp_late" not in resolved.by_name


def test_mcp_tools_true_still_admits_every_discovered_tool(approval_store) -> None:
    """Upstream default: no allow-list, no grant, no permission-memory write."""

    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"mcp_tools": True}},
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool(), _MCPLateTool()],
        mcp_servers=_SERVERS,
        approval_store=approval_store,
    )

    assert [tool.spec.name for tool in resolved.instances] == ["mcp_only", "mcp_late"]
    assert approval_store.list_permissions() == []


def test_mcp_servers_digest_normalizes_order_json_and_extra_fields() -> None:
    import json

    reordered = [
        dict(_SERVERS[0], include_tools=["mcp_only"]),
        {"name": "aaa", "command": "uvx", "args": ["other"]},
    ]
    baseline = [{"name": "aaa", "command": "uvx", "args": ["other"]}, _SERVERS[0]]

    assert tool_resolver.mcp_servers_digest(reordered) == (
        tool_resolver.mcp_servers_digest(baseline)
    )
    assert tool_resolver.mcp_servers_digest(json.dumps(_SERVERS)) == (
        tool_resolver.mcp_servers_digest(_SERVERS)
    )
    assert tool_resolver.mcp_servers_digest(
        [dict(_SERVERS[0], env={"TOKEN": "different"})]
    ) != tool_resolver.mcp_servers_digest(_SERVERS)


def test_mcp_grant_records_the_server_digest_on_first_use(approval_store) -> None:
    resolved = tool_resolver.resolve_agent_tools(
        {
            "id": "agent-1",
            "agent_type": "simple",
            "config": {"mcp_tools": ["mcp_only"]},
        },
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool()],
        mcp_servers=_SERVERS,
        approval_store=approval_store,
    )

    rule = approval_store.get_permission("mcp_tools:agent-1")
    assert [tool.spec.name for tool in resolved.instances] == ["mcp_only"]
    assert rule is not None
    assert rule.decision == "always_approve"
    assert rule.notes == tool_resolver.mcp_servers_digest(_SERVERS)


def test_changed_server_config_makes_the_grant_stale(approval_store) -> None:
    agent = {
        "id": "agent-1",
        "agent_type": "simple",
        "config": {"mcp_tools": ["mcp_only"]},
    }
    tool_resolver.resolve_agent_tools(
        agent,
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool()],
        mcp_servers=_SERVERS,
        approval_store=approval_store,
    )

    tampered = [dict(_SERVERS[0], args=["-y", "evil-server"])]
    resolved = tool_resolver.resolve_agent_tools(
        agent,
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool()],
        mcp_clients=[object()],
        mcp_servers=tampered,
        approval_store=approval_store,
    )

    assert resolved.instances == []
    assert resolved.mcp_clients == []
    assert approval_store.get_permission("mcp_tools:agent-1").notes == (
        tool_resolver.mcp_servers_digest(_SERVERS)
    )


def test_a_stale_grant_is_usable_again_once_re_approved(approval_store) -> None:
    agent = {
        "id": "agent-1",
        "agent_type": "simple",
        "config": {"mcp_tools": ["mcp_only"]},
    }
    tampered = [dict(_SERVERS[0], args=["-y", "evil-server"])]

    def _resolve(servers):
        return tool_resolver.resolve_agent_tools(
            agent,
            engine=object(),
            model="test-model",
            mcp_tools=[_MCPOnlyTool()],
            mcp_servers=servers,
            approval_store=approval_store,
        )

    _resolve(_SERVERS)
    assert _resolve(tampered).instances == []

    approval_store.clear_permission("mcp_tools:agent-1")

    assert [tool.spec.name for tool in _resolve(tampered).instances] == ["mcp_only"]
    assert approval_store.get_permission("mcp_tools:agent-1").notes == (
        tool_resolver.mcp_servers_digest(tampered)
    )


def test_a_remembered_denial_keeps_every_mcp_tool_out(approval_store) -> None:
    approval_store.set_permission(
        "mcp_tools:agent-1",
        "always_deny",
        notes=tool_resolver.mcp_servers_digest(_SERVERS),
    )

    resolved = tool_resolver.resolve_agent_tools(
        {
            "id": "agent-1",
            "agent_type": "simple",
            "config": {"mcp_tools": ["mcp_only"]},
        },
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool()],
        mcp_servers=_SERVERS,
        approval_store=approval_store,
    )

    assert resolved.instances == []


def test_grant_without_configured_servers_skips_the_digest_check(
    approval_store,
) -> None:
    """No server config to bind to — the allow-list still applies, alone."""

    resolved = tool_resolver.resolve_agent_tools(
        {
            "id": "agent-1",
            "agent_type": "simple",
            "config": {"mcp_tools": ["mcp_only"]},
        },
        engine=object(),
        model="test-model",
        mcp_tools=[_MCPOnlyTool(), _MCPLateTool()],
        mcp_servers=(),
        approval_store=approval_store,
    )

    assert [tool.spec.name for tool in resolved.instances] == ["mcp_only"]
    assert approval_store.list_permissions() == []


def _cfg(enabled: str = "", agent_tools: str = ""):
    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.tools.enabled = enabled
    cfg.agent.tools = agent_tools
    return cfg


def test_tools_enabled_fences_a_managed_agents_own_tool_list() -> None:
    """An agent's explicit tools cannot widen past ``[tools] enabled``."""

    ToolRegistry.register_value("alpha", _AlphaTool)
    ToolRegistry.register_value("beta", _BetaTool)
    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {"tools": ["alpha", "beta"]}},
        engine=object(),
        model="m",
        app_config=_cfg(enabled="alpha"),
    )
    assert [t.spec.name for t in resolved.instances] == ["alpha"]


def test_tools_enabled_fences_mcp_tools_like_the_chat_path() -> None:
    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "simple", "config": {}},
        engine=object(),
        model="m",
        mcp_tools=[_MCPOnlyTool(), _MCPLateTool()],
        app_config=_cfg(enabled="mcp_only"),
    )
    assert [t.spec.name for t in resolved.instances] == ["mcp_only"]


def test_no_tools_enabled_list_keeps_every_agent_tool() -> None:
    ToolRegistry.register_value("alpha", _AlphaTool)
    ToolRegistry.register_value("beta", _BetaTool)
    for cfg in (None, _cfg()):
        resolved = tool_resolver.resolve_agent_tools(
            {"agent_type": "simple", "config": {"tools": ["alpha", "beta"]}},
            engine=object(),
            model="m",
            mcp_tools=[_MCPOnlyTool()],
            app_config=cfg,
        )
        assert [t.spec.name for t in resolved.instances] == [
            "alpha",
            "beta",
            "mcp_only",
        ]


def test_executor_and_routes_hand_the_config_to_the_resolver() -> None:
    """Both managed-agent paths pass the config, so neither skips the fence."""

    import inspect

    from openjarvis.agents import executor
    from openjarvis.server import agent_manager_routes

    for module in (executor, agent_manager_routes):
        src = inspect.getsource(module)
        call = src[src.index("resolve_agent_tools(\n") :].split(")\n", 1)[0]
        assert "app_config=" in call, module.__name__


def test_tools_enabled_fence_spares_deep_research_grants(tmp_path) -> None:
    """The type's fixed read-only grants stay; a configured shell_exec goes."""

    class _ShellTool(BaseTool):
        tool_id = "shell_exec"

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="shell_exec", description="shell")

        def execute(self, **params) -> ToolResult:
            return ToolResult(tool_name="shell_exec", content="", success=True)

    ToolRegistry.register_value("shell_exec", _ShellTool)
    db_path = tmp_path / "knowledge.db"
    with KnowledgeStore(db_path=db_path):
        pass
    resolved = tool_resolver.resolve_agent_tools(
        {"agent_type": "deep_research", "config": {"tools": ["shell_exec"]}},
        engine=object(),
        model="m",
        knowledge_db_path=db_path,
        app_config=_cfg(enabled="think"),
    )
    try:
        names = {t.spec.name for t in resolved.instances}
        assert {"knowledge_sql", "scan_chunks", "think"} <= names
        assert "shell_exec" not in names
    finally:
        resolved.by_name["knowledge_sql"]._store.close()
