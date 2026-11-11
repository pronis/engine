"""``POST /v1/policy/decide`` — the approval queue, opened to an outside agent.

Flag off (``security.policy_decide_endpoint``, the default) the endpoint does
not exist and the rest of the approval router is untouched; on, a proposed
tool call is classified by the rules ``shell_exec`` already uses and ruled on
against the bars in ``[security.approval_policy]``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    TIER_HIGH,
    TIER_LOW,
    ApprovalStore,
)

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - the server extra is not installed
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")


def _config(*, enabled: bool, interactive="write", autonomous="read",
            headless="none", sandboxed="none") -> SimpleNamespace:
    policy = SimpleNamespace(
        enabled=True,
        interactive=interactive,
        autonomous=autonomous,
        headless=headless,
        sandboxed=sandboxed,
    )
    security = SimpleNamespace(
        policy_decide_endpoint=enabled, approval_policy=policy
    )
    return SimpleNamespace(security=security)


@pytest.fixture
def store(tmp_path):
    import openjarvis.server.approval_routes as ar

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    original = ar._store
    ar._store = store
    yield store
    ar._store = original
    store.close()


def _client(config) -> "TestClient":
    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.config = config
    return TestClient(app)


@pytest.fixture
def on(store):  # noqa: ARG001 — the store fixture injects itself
    return _client(_config(enabled=True))


# ---------------------------------------------------------------------------
# Flag off = upstream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [None, _config(enabled=False), _config(enabled="yes")],
    ids=["no-config", "false", "not-True"],
)
def test_flag_off_the_endpoint_does_not_exist(store, config):  # noqa: ARG001
    client = _client(config)
    decide = client.post("/v1/policy/decide", json={"tool": "bash",
                                                    "input": {"command": "ls"}})
    assert decide.status_code == 404
    assert client.get("/v1/approvals/whatever").status_code == 404


def test_flag_off_leaves_the_rest_of_the_router_alone(store):
    client = _client(None)
    action = store.queue_action(
        action_type="file_write", description="write", payload={},
        permission_key="file_write:x", tier=TIER_LOW,
    )
    pending = client.get("/v1/approvals/pending")
    assert pending.status_code == 200
    assert [a["id"] for a in pending.json()["actions"]] == [action.id]
    assert client.post(f"/v1/approvals/{action.id}/approve").status_code == 200
    assert store.get_action(action.id).status == STATUS_APPROVED


def test_flag_off_never_parks_anything(store):
    _client(_config(enabled=False)).post(
        "/v1/policy/decide", json={"tool": "bash", "input": {"command": "rm -rf /"}}
    )
    assert store.list_pending() == []


# ---------------------------------------------------------------------------
# Flag on — the verdicts
# ---------------------------------------------------------------------------


def test_under_the_bar_is_allowed_without_parking(on, store):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "ls -la"},
        "context": "interactive",
    }).json()
    assert body == {"decision": "allow", "class": "read"}
    assert store.list_pending() == []


def test_above_the_bar_parks_and_asks(on, store):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive", "agent": "omp-hai",
    }).json()
    assert body["decision"] == "ask"
    assert body["class"] == "destructive"
    assert body["reason"]
    action_id = body["approval"]["action_id"]
    assert body["approval"]["poll"] == f"/v1/approvals/{action_id}"

    action = store.get_action(action_id)
    assert action.status == STATUS_PENDING
    assert action.tier == TIER_HIGH
    assert action.permission_key == "agent_tool_call:bash:destructive"
    assert action.payload["agent"] == "omp-hai"
    assert action.payload["tool"] == "bash"
    assert action.payload["class"] == "destructive"
    assert action.payload["arguments"] == {"command": "rm -rf build"}


def test_the_default_context_is_the_acp_default(on):
    """No ``context`` means ``autonomous`` — read passes, write asks."""
    allowed = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "cat x"}}).json()
    asked = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "mkdir x"}}).json()
    assert allowed["decision"] == "allow"
    assert (asked["decision"], asked["class"]) == ("ask", "write")


def test_install_asks_even_under_the_highest_bar(store):
    client = _client(_config(enabled=True, headless="destructive"))
    body = client.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "pip install requests"},
        "context": "headless",
    }).json()
    assert (body["decision"], body["class"]) == ("ask", "install")


def test_a_sandboxed_call_runs_up_to_its_own_bar_install_included(store):
    client = _client(_config(enabled=True, sandboxed="destructive"))
    cases = (("pip install requests", "install"), ("rm -rf build", "destructive"))
    for command, cls in cases:
        body = client.post("/v1/policy/decide", json={
            "tool": "bash", "input": {"command": command}, "context": "sandboxed",
        }).json()
        assert (body["decision"], body["class"]) == ("allow", cls)
    assert store.list_pending() == []


def test_sandboxed_asks_for_everything_by_default(store):
    client = _client(_config(enabled=True))
    body = client.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "ls"}, "context": "sandboxed",
    }).json()
    assert body["decision"] == "ask"


def test_a_tool_without_a_command_uses_the_tool_name_map(on):
    body = on.post("/v1/policy/decide", json={
        "tool": "file_delete", "input": {"path": "notes.md"},
        "context": "interactive",
    }).json()
    assert (body["decision"], body["class"]) == ("ask", "destructive")


# ---------------------------------------------------------------------------
# Remembered rules are honoured before anything is parked
# ---------------------------------------------------------------------------


def test_a_remembered_always_approve_allows_without_parking(on, store):
    store.set_permission(
        "agent_tool_call:bash", DECISION_ALWAYS_APPROVE, approved=True
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body == {"decision": "allow", "class": "destructive"}
    assert store.list_pending() == []


def test_a_remembered_always_deny_denies_without_parking(on, store):
    store.set_permission(
        "agent_tool_call:bash:destructive", DECISION_ALWAYS_DENY, approved=False
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body["decision"] == "deny"
    assert body["class"] == "destructive"
    assert "agent_tool_call:bash:destructive" in body["reason"]
    assert store.list_pending() == []


def test_a_remembered_rule_for_one_class_does_not_cover_another(on, store):
    store.set_permission(
        "agent_tool_call:bash:write", DECISION_ALWAYS_APPROVE, approved=True
    )
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    assert body["decision"] == "ask"


# ---------------------------------------------------------------------------
# A call naming a secret path asks in every context
# ---------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path, monkeypatch):
    from openjarvis.security import approval_policy as ap

    monkeypatch.setenv("HOME", str(tmp_path))
    yield tmp_path
    ap.configure_secret_paths(None)


def _decide(client, tool, tool_input, context="interactive"):
    return client.post("/v1/policy/decide", json={
        "tool": tool, "input": tool_input, "context": context,
    }).json()


def test_a_secret_path_asks_below_the_bar(store, home):
    client = _client(_config(enabled=True, interactive="write", autonomous="write"))
    cases = (
        ("bash", {"command": "cat ~/.config/hai/tokens/cockpit"}),
        ("read", {"path": f"{home}/.config/hai/tokens/cockpit"}),
    )
    for tool, tool_input in cases:
        for context in ("interactive", "autonomous"):
            body = _decide(client, tool, tool_input, context)
            assert body["decision"] == "ask", (tool, context)
            assert "secret" in body["reason"]
            assert store.get_action(body["approval"]["action_id"]).payload["secret"]
    assert _decide(client, "bash", {"command": "cat README.md"}) == {
        "decision": "allow", "class": "read",
    }


def test_a_secret_path_asks_in_a_sandbox_with_the_highest_bar(store, home):
    client = _client(_config(enabled=True, sandboxed="destructive"))
    body = _decide(client, "bash", {"command": "cat ~/.config/hai/x"}, "sandboxed")
    assert body["decision"] == "ask"
    ok = _decide(client, "bash", {"command": "ls"}, "sandboxed")
    assert ok["decision"] == "allow"


@pytest.mark.parametrize("key", ["agent_tool_call:bash", "agent_tool_call:bash:read"])
def test_a_remembered_always_does_not_cover_a_secret_path(store, home, key):
    client = _client(_config(enabled=True, interactive="write"))
    store.set_permission(key, DECISION_ALWAYS_APPROVE, approved=True)
    assert _decide(client, "bash", {"command": "cat README.md"})["decision"] == "allow"
    body = _decide(client, "bash", {"command": "cat ~/.config/hai/tokens/cockpit"})
    assert body["decision"] == "ask"
    assert len(store.list_pending()) == 1


def test_a_remembered_always_deny_still_refuses_a_secret_path(store, home):
    client = _client(_config(enabled=True))
    store.set_permission(
        "agent_tool_call:bash", DECISION_ALWAYS_DENY, approved=False
    )
    body = _decide(client, "bash", {"command": "cat ~/.config/hai/x"})
    assert body["decision"] == "deny"
    assert store.list_pending() == []


def _park_secret(store, raiser="omp"):
    agent = _as(_writable(), raiser)
    proposal = {"tool": "bash", "input": {"command": "cat ~/.config/hai/x"}}
    parked = agent.post("/v1/policy/decide", json=proposal).json()
    return parked["approval"]["action_id"]


@pytest.mark.parametrize(
    "approvers, status", [([], 403), (["evals"], 403), (["cockpit"], 200)]
)
def test_only_a_named_approver_approves_a_secret_path(store, home, approvers, status):
    """Another principal's token is as easy to come by as the raiser's own."""
    action_id = _park_secret(store)
    config = _writable()
    config.security.always_ask_approvers = approvers
    answer = _as(config, WRITER).post(f"/v1/approvals/{action_id}/approve")
    assert answer.status_code == status
    expected = STATUS_PENDING if status == 403 else "approved"
    assert store.get_action(action_id).status == expected


def test_a_secret_path_is_answered_once_never_always(store, home):
    action_id = _park_secret(store)
    config = _writable()
    config.security.always_ask_approvers = [WRITER]
    owner = _as(config, WRITER)
    refused = owner.post(f"/v1/approvals/{action_id}/approve", json={"always": True})
    assert refused.status_code == 422
    assert store.list_permissions() == []
    assert store.get_action(action_id).status == STATUS_PENDING


def test_a_configured_secret_root_asks_and_a_sibling_prefix_does_not(store, home):
    from openjarvis.security import approval_policy as ap

    client = _client(_config(enabled=True, interactive="write"))
    notes = home / "notes"
    assert _decide(client, "read", {"path": f"{notes}/a.md"})["decision"] == "allow"
    ap.configure_secret_paths(SimpleNamespace(secret_paths=[str(notes)]))
    for tool_input in ({"path": f"{notes}/a.md"}, {"command": f"cat {notes}"}):
        assert _decide(client, "bash", tool_input)["decision"] == "ask"
    for command in (f"cat {notes}x/a.md", "cat ~/.config/hairy/x"):
        assert _decide(client, "bash", {"command": command})["decision"] == "allow"


# ---------------------------------------------------------------------------
# Polling, and rejected requests
# ---------------------------------------------------------------------------


def test_the_poll_url_reports_the_answer(on):
    body = on.post("/v1/policy/decide", json={
        "tool": "bash", "input": {"command": "rm -rf build"},
        "context": "interactive",
    }).json()
    poll = body["approval"]["poll"]
    assert on.get(poll).json()["status"] == STATUS_PENDING
    on.post(f"{poll}/approve")
    assert on.get(poll).json()["status"] == STATUS_APPROVED
    assert on.get("/v1/approvals/nosuchaction").status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"tool": "  "},
        {"tool": "bash", "input": "rm -rf build"},
        {"tool": "bash", "input": {"command": "ls"}, "context": "sideways"},
    ],
    ids=["no-tool", "blank-tool", "input-not-an-object", "unknown-context"],
)
def test_a_malformed_proposal_is_refused(on, store, payload):
    assert on.post("/v1/policy/decide", json=payload).status_code == 422
    assert store.list_pending() == []


# ---------------------------------------------------------------------------
# The owner's side: GET /v1/policy, POST /v1/policy/rules, POST /v1/policy/bar
# ---------------------------------------------------------------------------

WRITER = "cockpit"


def _as(config, principal) -> "TestClient":
    """A client whose requests carry *principal*, as AuthMiddleware records it."""
    from openjarvis.server.approval_routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.config = config

    @app.middleware("http")
    async def _principal(request, call_next):
        if principal:
            request.state.principal = principal
        return await call_next(request)

    return TestClient(app)


def _writable(**bars) -> SimpleNamespace:
    config = _config(enabled=True, **bars)
    config.security.policy_write_principals = [WRITER]
    return config


def test_flag_off_the_owner_routes_do_not_exist(store):  # noqa: ARG001
    config = _config(enabled=False)
    config.security.policy_write_principals = [WRITER]
    client = _as(config, WRITER)
    assert client.get("/v1/policy").status_code == 404
    rule = {"tool": "bash", "decision": "allow"}
    assert client.post("/v1/policy/rules", json=rule).status_code == 404
    assert client.post("/v1/policy/bar", json={"bar": "write"}).status_code == 404


def test_the_policy_reads_the_bars_and_only_agent_rules(store):
    store.set_permission("agent_tool_call:bash:network", DECISION_ALWAYS_APPROVE)
    store.set_permission("email:send", DECISION_ALWAYS_APPROVE)
    body = _as(_writable(), "surface").get("/v1/policy").json()
    assert body["context"] == "autonomous"
    assert body["bars"] == {
        "interactive": "write", "autonomous": "read", "headless": "none",
        "sandboxed": "none",
    }
    assert "install" not in body["choices"] and "install" in body["classes"]
    keys = [r["permission_key"] for r in body["rules"]]
    assert keys == ["agent_tool_call:bash:network"]


def test_a_writer_rule_is_what_decide_answers_next(store):
    client = _as(_writable(), WRITER)
    proposal = {"tool": "bash", "input": {"command": "curl https://example.com"}}
    assert client.post("/v1/policy/decide", json=proposal).json()["decision"] == "ask"

    key = "agent_tool_call:bash:network"
    rule = {"tool": "bash", "class": "network", "decision": "allow"}
    answer = client.post("/v1/policy/rules", json=rule)
    assert answer.json() == {"key": key, "decision": "allow"}
    assert store.get_permission(key).notes == "set by cockpit"
    parked = len(store.list_pending())
    assert client.post("/v1/policy/decide", json=proposal).json()["decision"] == "allow"
    assert len(store.list_pending()) == parked

    client.post("/v1/policy/rules", json={**rule, "decision": "clear"})
    assert store.get_permission(key) is None
    assert client.post("/v1/policy/decide", json=proposal).json()["decision"] == "ask"


def test_a_coarse_deny_rule_covers_every_class(store):
    client = _as(_writable(), WRITER)
    client.post("/v1/policy/rules", json={"tool": "bash", "decision": "deny"})
    assert store.get_permission("agent_tool_call:bash").decision == DECISION_ALWAYS_DENY
    proposal = {"tool": "bash", "input": {"command": "rm -rf /tmp/x"}}
    verdict = client.post("/v1/policy/decide", json=proposal).json()
    assert verdict["decision"] == "deny"


@pytest.mark.parametrize("principal, writers", [
    ("surface", [WRITER]),   # authenticated, just not named
    (None, [WRITER]),        # no auth middleware recorded anyone
    (WRITER, []),            # nobody named: nobody writes
])
def test_only_a_named_principal_changes_the_policy(store, tmp_path, monkeypatch,
                                                   principal, writers):
    config_file = tmp_path / "config.toml"
    original = '[security.approval_policy]\nautonomous = "read"\n'
    config_file.write_text(original)
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config_file))
    config = _config(enabled=True)
    config.security.policy_write_principals = writers
    client = _as(config, principal)

    rule = client.post("/v1/policy/rules", json={"tool": "bash", "decision": "allow"})
    bar = client.post("/v1/policy/bar", json={"bar": "destructive"})

    assert (rule.status_code, bar.status_code) == (403, 403)
    assert store.list_permissions() == []
    assert config.security.approval_policy.autonomous == "read"
    assert config_file.read_text() == original


@pytest.mark.parametrize("payload", [
    {"tool": "", "decision": "allow"},
    {"tool": "bash:network", "decision": "allow"},
    {"tool": "bash", "class": "root", "decision": "allow"},
    {"tool": "bash", "decision": "always"},
])
def test_a_malformed_rule_is_refused(store, payload):
    answer = _as(_writable(), WRITER).post("/v1/policy/rules", json=payload)
    assert answer.status_code == 422
    assert store.list_permissions() == []


def test_a_bar_change_is_live_and_rewrites_only_its_line(store, tmp_path, monkeypatch):  # noqa: ARG001
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        '[security.approval_policy]\n# the owner\'s note\nenabled = true\n'
        'interactive = "write"\nautonomous = "read"\n\n'
        '[other]\nautonomous = "read"\n'
    )
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config_file))
    client = _as(_writable(), WRITER)
    proposal = {"tool": "bash", "input": {"command": "curl https://example.com"}}
    assert client.post("/v1/policy/decide", json=proposal).json()["decision"] == "ask"

    answer = client.post("/v1/policy/bar", json={"bar": "network"})

    assert answer.json() == {"context": "autonomous", "bar": "network"}
    assert client.post("/v1/policy/decide", json=proposal).json()["decision"] == "allow"
    assert config_file.read_text() == (
        '[security.approval_policy]\n# the owner\'s note\nenabled = true\n'
        'interactive = "write"\nautonomous = "network"\n\n'
        '[other]\nautonomous = "read"\n'
    )


def test_a_context_the_config_predates_gains_its_line(store, tmp_path, monkeypatch):  # noqa: ARG001
    """A config written before ``sandboxed`` existed: the bar lands inside its
    section, before the comment that belongs to the next table."""
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        '[security.approval_policy]\nenabled = true\nautonomous = "read"\n'
        '# about the next table\n\n[other]\nx = 1\n'
    )
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config_file))
    config = _writable()

    answer = _as(config, WRITER).post(
        "/v1/policy/bar", json={"context": "sandboxed", "bar": "destructive"})

    assert answer.json() == {"context": "sandboxed", "bar": "destructive"}
    assert config.security.approval_policy.sandboxed == "destructive"
    assert config_file.read_text() == (
        '[security.approval_policy]\nenabled = true\nautonomous = "read"\n'
        'sandboxed = "destructive"\n# about the next table\n\n[other]\nx = 1\n'
    )


def test_a_bar_that_cannot_be_persisted_is_not_applied(store, tmp_path, monkeypatch):  # noqa: ARG001
    config_file = tmp_path / "config.toml"
    config_file.write_text('[security]\nrequire_auth = true\n')
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config_file))
    config = _writable()

    answer = _as(config, WRITER).post("/v1/policy/bar", json={"bar": "network"})

    assert answer.status_code == 409
    assert config.security.approval_policy.autonomous == "read"


@pytest.mark.parametrize("payload", [
    {"bar": "install"}, {"bar": "root"}, {"bar": "write", "context": "cron"},
])
def test_a_malformed_bar_is_refused(store, payload):  # noqa: ARG001
    config = _writable()
    assert _as(config, WRITER).post("/v1/policy/bar", json=payload).status_code == 422
    assert config.security.approval_policy.autonomous == "read"


def test_always_on_an_agent_call_needs_a_writer_but_once_does_not(store):
    agent = _as(_writable(), "omp")
    other = _as(_writable(), "surface")
    proposal = {"tool": "bash", "input": {"command": "curl https://example.com"}}
    first, second = (
        agent.post("/v1/policy/decide", json=proposal).json()["approval"]["action_id"]
        for _ in range(2)
    )

    refused = other.post(f"/v1/approvals/{first}/approve", json={"always": True})
    assert refused.status_code == 403
    assert store.list_permissions() == []
    assert store.get_action(first).status == STATUS_PENDING

    assert other.post(f"/v1/approvals/{first}/approve").status_code == 200
    assert store.get_action(first).status == STATUS_APPROVED

    owner = _as(_writable(), WRITER)
    always = owner.post(f"/v1/approvals/{second}/approve", json={"always": True})
    assert always.status_code == 200
    assert store.get_permission("agent_tool_call:bash:network") is not None


@pytest.mark.parametrize("route", ["/v1/policy/decide", "/v1/approvals"])
def test_the_terminal_rides_on_the_row_and_its_event(store, route):
    """The cockpit tab the asking agent runs in reaches the parked row and the
    bus event, so the cockpit can mark the approval seen with that tab; a name
    that is not a plain tmux session name is dropped, not stored."""
    from fastapi import Request

    events = []
    store.bus = SimpleNamespace(publish=lambda kind, data: events.append(data))
    app = _client(_config(enabled=True)).app

    @app.middleware("http")
    async def _principal(request: Request, call_next):
        request.state.principal = "claude-code"
        return await call_next(request)

    client = TestClient(app)
    ask = {"tool": "bash", "input": {"command": "rm -rf build"},
           "context": "interactive"}

    def park(terminal):
        body = client.post(route, json={**ask, "terminal": terminal}).json()
        return store.get_action((body.get("approval") or body)["action_id"])

    action = park("hai-claude-2")
    assert action.payload["terminal"] == "hai-claude-2"
    assert events[-1]["terminal"] == "hai-claude-2"
    for bad in ("../hai; rm", "", 7, "x" * 65):
        action = park(bad)
        assert "terminal" not in action.payload
        assert "terminal" not in events[-1]


@pytest.mark.parametrize("answer, body", [
    ("approve", None), ("approve", {"always": True}), ("deny", None),
])
def test_the_principal_that_parked_a_call_never_answers_it(store, answer, body):
    """The agent can read its own token off its environment: answering its own
    row would be no gate at all. It may only take the row down (its terminal
    answered), and nobody else may."""
    agent = _as(_writable(), "omp")
    proposal = {"tool": "bash", "input": {"command": "curl https://example.com"}}
    parked = agent.post("/v1/policy/decide", json=proposal).json()
    action_id = parked["approval"]["action_id"]
    assert store.get_action(action_id).payload["principal"] == "omp"

    refused = agent.post(f"/v1/approvals/{action_id}/{answer}", json=body)

    assert refused.status_code == 403
    assert store.get_action(action_id).status == STATUS_PENDING
    assert store.list_permissions() == []
    withdraw = f"/v1/approvals/{action_id}/withdraw"
    assert _as(_writable(), WRITER).post(withdraw).status_code == 403
    assert agent.post(withdraw).json()["status"] == STATUS_EXPIRED
