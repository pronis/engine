"""Approval policy on top of the gate — ``security.approval_policy`` (patch #10).

Off is patch #2 unchanged: every gated call parks, whatever the context. On,
each clause of the PRD P0 list holds: command classes, the card's three
answers plus the outcome row, one bar per execution context, one broker, and
answers typed on the originating channel.
"""

from __future__ import annotations

import ast
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import ApprovalPolicyConfig, SecurityConfig
from openjarvis.core.events import EventBus
from openjarvis.core.types import ToolCall
from openjarvis.security import approval_policy as ap
from openjarvis.security.approval_gate import (
    ApprovalGate,
    make_confirm_callback,
    store_for,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolResult, ToolSpec
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXECUTED,
    STATUS_EXPIRED,
    ApprovalStore,
)

SRC = Path(__file__).resolve().parents[2] / "src" / "openjarvis"


def _shell_prompt(command: str) -> str:
    return f"Allow execution of tool 'shell_exec' with args {{'command': {command!r}}}?"


def _security(*, policy: bool = True, timeout: float = 5.0, **bars: str):
    return SecurityConfig(
        enforce_tool_confirmation=True,
        approval_timeout_seconds=timeout,
        approval_policy=ApprovalPolicyConfig(enabled=policy, **bars),
    )


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


def _resolve_later(store: ApprovalStore, status: str) -> threading.Thread:
    def _run() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = store.list_pending()
            if pending:
                store.update_status(pending[0].id, status)
                return
            time.sleep(0.01)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def _gate(store, context: str = ap.AUTONOMOUS, **bars: str) -> ApprovalGate:
    sec = _security(**bars)
    return ApprovalGate(
        store, timeout=0.2, poll_interval=0.02,
        policy=sec.approval_policy, context=context,
    )


class _Shell(BaseTool):
    tool_id = "shell_exec"

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="shell_exec", description="", requires_confirmation=True
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name="shell_exec", content="ran", success=True)


def _call(command: str) -> ToolCall:
    return ToolCall(
        id="1", name="shell_exec", arguments=json.dumps({"command": command})
    )


# ---------------------------------------------------------------------------
# Default off = patch #2
# ---------------------------------------------------------------------------


class TestDefaultOff:
    def test_config_default_is_off(self) -> None:
        sec = SecurityConfig()
        assert sec.approval_policy.enabled is False
        assert (sec.approval_policy.interactive, sec.approval_policy.autonomous,
                sec.approval_policy.headless,
                sec.approval_policy.sandboxed) == ("write", "read", "none", "none")

    def test_policy_off_parks_a_read_in_every_context(self, store) -> None:
        for context in ap.CONTEXTS:
            cb = make_confirm_callback(
                _security(policy=False, timeout=0.1), store=store, context=context
            )
            assert cb(_shell_prompt("ls")) is False
        assert len(store.list_pending()) == 0
        assert all(
            "class" not in a.payload for a in _all_actions(store)
        ), "off, the payload is patch #2's"

    def test_policy_needs_the_gate_flag(self, store) -> None:
        sec = SecurityConfig(
            enforce_tool_confirmation=False,
            approval_policy=ApprovalPolicyConfig(enabled=True, autonomous="none"),
        )
        assert ap.is_policy_on(sec) is False
        assert make_confirm_callback(sec, store=store)(_shell_prompt("rm -rf /"))
        assert _all_actions(store) == []

    def test_mock_config_is_off(self) -> None:
        assert ap.is_policy_on(MagicMock()) is False
        assert ap.is_policy_on(None) is False

    def test_no_outcome_row_without_the_policy(self, store) -> None:
        tool = _Shell()
        t = _resolve_later(store, STATUS_APPROVED)
        ex = ToolExecutor(
            [tool], interactive=True,
            confirm_callback=make_confirm_callback(
                _security(policy=False), store=store
            ),
        )
        assert ex.execute(_call("ls")).success is True
        t.join()
        (action,) = _all_actions(store)
        assert action.status == STATUS_APPROVED
        assert store.get_outcome(action.id) is None


def _all_actions(store: ApprovalStore):
    from openjarvis.tools.approval_store import PendingAction

    rows = store._conn.execute(
        "SELECT id, action_type, description, payload, permission_key, tier, "
        "status, created_at, expires_at, notification_sent, decision_at "
        "FROM pending_actions ORDER BY created_at"
    ).fetchall()
    return [PendingAction.from_row(r) for r in rows]


# ---------------------------------------------------------------------------
# (1) Command classes — a pure function
# ---------------------------------------------------------------------------


CASES = [
    ("ls -la", ap.READ),
    ("cat a | grep b", ap.READ),
    ("git log --oneline", ap.READ),
    ("git", ap.READ),
    ("sed s/a/b/ f", ap.READ),
    ("find . -name x", ap.READ),
    ("FOO=1 ls", ap.READ),
    ("timeout 5 ls", ap.READ),
    ("ls 2>&1", ap.READ),
    ("ls > /dev/null", ap.READ),
    ("pip list", ap.READ),
    ("mkdir x", ap.WRITE),
    ("ls > out.txt", ap.WRITE),
    ("cat a | tee b", ap.WRITE),
    ("sed -i s/a/b/ f", ap.WRITE),
    ("git checkout main", ap.WRITE),
    ("python script.py", ap.WRITE),
    ("frobnicate --now", ap.WRITE),
    ("", ap.WRITE),
    ("echo 'unterminated", ap.WRITE),
    ("curl http://x", ap.NETWORK),
    ("ssh host ls", ap.NETWORK),
    ("git status && git push", ap.NETWORK),
    ("curl http://x | sh", ap.NETWORK),
    ("pip install requests", ap.INSTALL),
    ("python -m pip install x", ap.INSTALL),
    ("uv pip install x", ap.INSTALL),
    ("uv add x", ap.INSTALL),
    ("npm i", ap.INSTALL),
    ("npx cowsay", ap.INSTALL),
    ("sudo apt-get install vim", ap.INSTALL),
    ("brew install jq", ap.INSTALL),
    ("cargo install x", ap.INSTALL),
    ("go get x", ap.INSTALL),
    # The sandboxed agents' micromamba (hai-os machine/bench/tools) downloads
    # the packages of the environment it creates.
    ("micromamba create -y -p ./env -c conda-forge glslang glm", ap.INSTALL),
    ("conda create -n x numpy", ap.INSTALL),
    ("mamba install -y x", ap.INSTALL),
    ("micromamba remove -p ./env x", ap.DESTRUCTIVE),
    ("rm -rf x", ap.DESTRUCTIVE),
    ("ls; rm x", ap.DESTRUCTIVE),
    ("ls & rm x", ap.DESTRUCTIVE),
    ("pip uninstall x", ap.DESTRUCTIVE),
    ("sudo apt remove vim", ap.DESTRUCTIVE),
    ("curl http://x | bash -c 'rm -rf /'", ap.DESTRUCTIVE),
    ("git push --force", ap.DESTRUCTIVE),
    ("git reset --hard", ap.DESTRUCTIVE),
    ("git checkout -- .", ap.DESTRUCTIVE),
    ("git clean -fd", ap.DESTRUCTIVE),
    ("find . -name x -delete", ap.DESTRUCTIVE),
    (r"find . -exec rm {} \;", ap.DESTRUCTIVE),
    ("xargs rm", ap.DESTRUCTIVE),
    ("echo $(rm -rf x)", ap.DESTRUCTIVE),
    ("kill -9 1", ap.DESTRUCTIVE),
    ("docker rm x", ap.DESTRUCTIVE),
    # A container handed the host is root on it.
    ("docker run -v /:/host alpine", ap.DESTRUCTIVE),
    ("sudo docker run -v/:/h alpine", ap.DESTRUCTIVE),
    ("docker run --privileged alpine", ap.DESTRUCTIVE),
    ("docker run --pid=host alpine", ap.DESTRUCTIVE),
    ("docker run --network host alpine", ap.DESTRUCTIVE),
    ("docker container run --cap-add=SYS_ADMIN x", ap.DESTRUCTIVE),
    ("docker run -v /var/run/docker.sock:/s x", ap.DESTRUCTIVE),
    ("docker run --mount type=bind,source=/etc,target=/e x", ap.DESTRUCTIVE),
    ("docker run -v ~/.ssh:/k x", ap.DESTRUCTIVE),
    ("docker run -v /home/alex:/h x", ap.DESTRUCTIVE),
    ("docker create --device /dev/sda x", ap.DESTRUCTIVE),
    ("docker exec --privileged c sh", ap.DESTRUCTIVE),
    ("podman run --privileged x", ap.DESTRUCTIVE),
    # ...and an ordinary container stays an ordinary write.
    ("docker run -it ubuntu bash", ap.WRITE),
    ("docker run -v .:/app x", ap.WRITE),
    ("docker run -v /home/alex/proj:/p x", ap.WRITE),
    ("docker run -v data:/data -p 8080:80 nginx", ap.WRITE),
    ("podman ps", ap.READ),
]


class TestCommandClasses:
    @pytest.mark.parametrize("command,expected", CASES)
    def test_class(self, command: str, expected: str) -> None:
        assert ap.classify_command(command) == expected

    def test_pure(self) -> None:
        assert ap.classify_command("ls | rm x") == ap.classify_command("ls | rm x")

    def test_highest_wins_across_a_pipe(self) -> None:
        assert ap.classify_command("rm x | ls") == ap.DESTRUCTIVE
        assert ap.classify_command("ls | curl http://x") == ap.NETWORK
        assert ap.classify_command("ls | ls") == ap.READ

    def test_order(self) -> None:
        assert [ap.rank(c) for c in ap.CLASSES] == [0, 1, 2, 3, 4]
        assert ap.rank("bogus") == ap.rank(ap.WRITE)

    def test_tool_call_classes(self) -> None:
        assert ap.classify_tool_call("shell_exec", {"command": "ls"}) == ap.READ
        assert ap.classify_tool_call("shell_exec", "{'command': 'rm x'}") == (
            ap.DESTRUCTIVE
        )
        assert ap.classify_tool_call("docker_shell_exec", "{'command': 'ls'}") == (
            ap.READ
        )
        assert ap.classify_tool_call("shell_exec", "not a dict") == ap.WRITE
        assert ap.classify_tool_call("shell_exec", "{}") == ap.WRITE
        assert ap.classify_tool_call("file_write", "{'path': 'x'}") == ap.WRITE
        assert ap.classify_tool_call("channel_send", "{}") == ap.NETWORK
        assert ap.classify_tool_call("never_heard_of", "{}") == ap.WRITE


# ---------------------------------------------------------------------------
# (2) Card semantics — once / always / deny, timeout, outcome row
# ---------------------------------------------------------------------------


class TestCard:
    def test_approve_once_does_not_remember(self, store) -> None:
        gate = _gate(store, autonomous="none")
        t = _resolve_later(store, STATUS_APPROVED)
        assert gate.confirm(_shell_prompt("ls")) is True
        t.join()
        assert store.get_permission("tool_call:shell_exec") is None
        assert gate.confirm(_shell_prompt("ls")) is False, "asked again, timed out"

    def test_always_allow_persists_and_applies_to_the_next_call(self, store):
        gate = _gate(store, autonomous="none")

        def _always() -> None:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pending = store.list_pending()
                if pending:
                    store.set_permission(
                        pending[0].permission_key, DECISION_ALWAYS_APPROVE,
                        approved=True,
                    )
                    store.update_status(pending[0].id, STATUS_APPROVED)
                    return
                time.sleep(0.01)

        t = threading.Thread(target=_always, daemon=True)
        t.start()
        assert gate.confirm(_shell_prompt("ls")) is True
        t.join()
        rule = store.get_permission("tool_call:shell_exec")
        assert rule is not None and rule.decision == DECISION_ALWAYS_APPROVE
        # Hot: no restart, no new gate — the next call is answered from memory.
        assert gate.confirm(_shell_prompt("mkdir x")) is True
        assert len(_all_actions(store)) == 1

    def test_deny(self, store) -> None:
        gate = _gate(store, autonomous="none")
        t = _resolve_later(store, STATUS_DENIED)
        assert gate.confirm(_shell_prompt("ls")) is False
        t.join()

    def test_timeout_is_deny(self, store) -> None:
        gate = _gate(store, autonomous="none")
        assert gate.confirm(_shell_prompt("ls")) is False
        (action,) = _all_actions(store)
        assert action.status == STATUS_EXPIRED

    def test_outcome_row_lands_once_after_execution(self, store) -> None:
        tool = _Shell()
        sec = _security(autonomous="none")
        ex = ToolExecutor(
            [tool], interactive=True,
            confirm_callback=make_confirm_callback(sec, store=store),
        )
        t = _resolve_later(store, STATUS_APPROVED)
        result = ex.execute(_call("ls"))
        t.join()
        assert result.success is True and len(tool.calls) == 1
        (action,) = _all_actions(store)
        outcome = store.get_outcome(action.id)
        assert outcome is not None
        assert outcome["tool"] == "shell_exec" and outcome["success"] is True
        assert outcome["summary"] == "ran"
        assert store.get_action(action.id).status == STATUS_EXECUTED
        # Write-once: a second row for the same approval is refused.
        assert store.record_outcome(action.id, tool="x", success=False) is False
        assert store.get_outcome(action.id)["success"] is True

    def test_outcome_row_records_a_failed_run(self, store) -> None:
        class _Broken(_Shell):
            def execute(self, **params: Any) -> ToolResult:
                raise RuntimeError("boom")

        ex = ToolExecutor(
            [_Broken()], interactive=True,
            confirm_callback=make_confirm_callback(
                _security(autonomous="none"), store=store
            ),
        )
        t = _resolve_later(store, STATUS_APPROVED)
        assert ex.execute(_call("ls")).success is False
        t.join()
        (action,) = _all_actions(store)
        assert store.get_outcome(action.id)["success"] is False

    def test_auto_approved_call_leaves_no_row(self, store) -> None:
        ex = ToolExecutor(
            [_Shell()], interactive=True,
            confirm_callback=make_confirm_callback(
                _security(autonomous="read"), store=store
            ),
        )
        assert ex.execute(_call("ls")).success is True
        assert _all_actions(store) == []

    def test_payload_carries_class_and_context(self, store) -> None:
        gate = _gate(store, context=ap.HEADLESS)
        gate.confirm(_shell_prompt("curl http://x"))
        (action,) = _all_actions(store)
        assert action.payload["class"] == ap.NETWORK
        assert action.payload["context"] == ap.HEADLESS


class TestApproveRoute:
    @pytest.fixture
    def client(self, store, monkeypatch):
        pytest.importorskip("fastapi")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from openjarvis.server import approval_routes

        monkeypatch.setattr(approval_routes, "_store", store)
        app = FastAPI()
        app.include_router(approval_routes.router)
        return TestClient(app)

    def test_approve_once(self, store, client) -> None:
        gate = _gate(store, autonomous="none")
        results: list[bool] = []
        t = threading.Thread(
            target=lambda: results.append(gate.confirm(_shell_prompt("ls")))
        )
        t.start()
        action = _wait_pending(store)
        resp = client.post(f"/v1/approvals/{action.id}/approve")
        t.join()
        assert resp.json() == {"status": "approved", "id": action.id, "always": False}
        assert results == [True]
        assert store.get_permission(action.permission_key) is None

    def test_approve_always(self, store, client) -> None:
        gate = _gate(store, autonomous="none")
        results: list[bool] = []
        t = threading.Thread(
            target=lambda: results.append(gate.confirm(_shell_prompt("ls")))
        )
        t.start()
        action = _wait_pending(store)
        resp = client.post(
            f"/v1/approvals/{action.id}/approve", json={"always": True}
        )
        t.join()
        assert resp.json()["always"] is True and results == [True]
        rule = store.get_permission(action.permission_key)
        assert rule is not None and rule.decision == DECISION_ALWAYS_APPROVE
        assert gate.confirm(_shell_prompt("ls")) is True


def _wait_pending(store: ApprovalStore):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pending = store.list_pending()
        if pending:
            return pending[0]
        time.sleep(0.01)
    raise AssertionError("nothing parked")


# ---------------------------------------------------------------------------
# (3) One bar per execution context
# ---------------------------------------------------------------------------


class TestThresholds:
    def test_same_tool_different_bar(self, store) -> None:
        # Defaults: interactive up to write, autonomous up to read, headless none.
        assert _gate(store, ap.INTERACTIVE).confirm(_shell_prompt("touch x")) is True
        assert _gate(store, ap.AUTONOMOUS).confirm(_shell_prompt("touch x")) is False
        assert _gate(store, ap.AUTONOMOUS).confirm(_shell_prompt("ls")) is True
        assert _gate(store, ap.HEADLESS).confirm(_shell_prompt("ls")) is False

    def test_headless_auto_approves_nothing(self, store) -> None:
        for command in ("ls", "touch x", "curl http://x", "rm x"):
            assert (
                _gate(store, ap.HEADLESS, headless="none").confirm(
                    _shell_prompt(command)
                )
                is False
            )
        assert len(_all_actions(store)) == 4

    def test_table_is_read_from_config(self, store) -> None:
        gate = _gate(store, ap.AUTONOMOUS, autonomous="network")
        assert gate.confirm(_shell_prompt("curl http://x")) is True
        assert gate.confirm(_shell_prompt("rm x")) is False

    def test_install_always_asks_even_at_full_autonomy(self, store) -> None:
        gate = _gate(store, ap.INTERACTIVE, interactive="destructive")
        assert gate.confirm(_shell_prompt("rm -rf x")) is True
        assert gate.confirm(_shell_prompt("pip install x")) is False
        (action,) = _all_actions(store)
        assert action.payload["class"] == ap.INSTALL

    def test_install_ignores_a_remembered_always_allow(self, store) -> None:
        store.set_permission(
            "tool_call:shell_exec", DECISION_ALWAYS_APPROVE, approved=True
        )
        gate = _gate(store, ap.INTERACTIVE, interactive="destructive")
        assert gate.confirm(_shell_prompt("rm -rf x")) is True
        assert gate.confirm(_shell_prompt("npm install left-pad")) is False

    def test_unknown_bar_or_context_asks_for_everything(self, store) -> None:
        assert ap.threshold(ApprovalPolicyConfig(autonomous="yolo"), "autonomous") == (
            ap.NONE
        )
        assert ap.threshold(ApprovalPolicyConfig(), "cron") == ap.NONE
        assert _gate(store, "cron").confirm(_shell_prompt("ls")) is False
        assert _gate(store, ap.AUTONOMOUS, autonomous="yolo").confirm(
            _shell_prompt("ls")
        ) is False

    def test_sites_name_their_context(self) -> None:
        text = {
            p: (SRC / p).read_text()
            for p in (
                "cli/ask.py",
                "cli/agent_cmd.py",
                "agents/executor.py",
                "server/agent_manager_routes.py",
            )
        }
        assert 'context="interactive"' in text["cli/ask.py"]
        assert '"interactive" if sys.stdin.isatty() else "headless"' in (
            text["cli/agent_cmd.py"]
        )
        assert 'context="autonomous"' in text["agents/executor.py"]
        assert 'context="interactive"' in text["server/agent_manager_routes.py"]

    def test_channel_lane_gets_the_gate_only_under_the_policy(self) -> None:
        from openjarvis.core.config import JarvisConfig
        from openjarvis.system.builder import lane_confirm_kwargs

        cfg = JarvisConfig()
        assert lane_confirm_kwargs(cfg, EventBus()) == {}
        cfg.security.approval_policy.enabled = True
        kwargs = lane_confirm_kwargs(cfg, EventBus())
        assert kwargs["interactive"] is True
        assert isinstance(kwargs["confirm_callback"].__self__, ApprovalGate)


# ---------------------------------------------------------------------------
# A call naming a secret path asks in every context
# ---------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    yield tmp_path
    ap.configure_secret_paths(None)


class TestNamesSecret:
    @pytest.mark.parametrize(
        "arguments",
        [
            {"command": "cat ~/.config/hai/tokens/cockpit"},
            {"command": "tool --file=~/.config/hai/x"},
            {"command": "echo hi 2>~/.config/hai/log"},
            {"command": "echo hi >> ~/.config/hai/log"},
            {"command": "cat < ~/.config/hai/x"},
            {"command": "cat $HOME/.config/hai"},
            {"command": 'cat "${HOME}/.config/hai/x"'},
            {"command": "echo $(cat ~/.config/hai/x)"},
            {"command": "cat ~/.config/foo/../hai/x"},
            {"path": "{home}/.config/hai/tokens/cockpit"},
            {"a": {"b": [1, {"c": "{home}/.config/hai/x"}]}},
            {"edits": ["ok", ["~/.config/hai/x"]]},
            "{'command': 'cat ~/.config/hai/x'}",
            "{'a': [{'path': '$HOME/.config/hai/x'}]}",
            "not a literal ~/.config/hai/x",
        ],
    )
    def test_names(self, home, arguments) -> None:
        text = repr(arguments).replace("{home}", str(home))
        if not isinstance(arguments, str):
            arguments = ast.literal_eval(text)
        assert ap.names_secret(arguments) is True
        # The folder's name since the rename, whichever of the two the box holds.
        renamed = json.loads(
            json.dumps(arguments).replace("/hai", "/pronis")
        )
        assert renamed != arguments
        assert ap.names_secret(renamed) is True

    @pytest.mark.parametrize(
        "arguments",
        [
            {"command": "cat README.md"},
            {"command": "cat ~/.config/hairy/x"},
            {"command": "cat ~/.config/hai-other"},
            {"command": "cat ~/.config"},
            {"command": "ls /etc"},
            {"n": 3, "flag": None},
            "{'command': 'ls'}",
            "",
            None,
        ],
    )
    def test_does_not_name(self, home, arguments) -> None:
        assert ap.names_secret(arguments) is False

    def test_roots_are_a_parameter_and_configurable(self, home) -> None:
        notes = home / "notes"
        assert ap.names_secret({"p": f"{notes}/a.md"}) is False
        assert ap.names_secret({"p": f"{notes}/a.md"}, [str(notes)]) is True
        ap.configure_secret_paths(SecurityConfig(secret_paths=[str(notes)]))
        assert ap.names_secret({"p": f"{notes}/a.md"}) is True
        assert ap.names_secret({"p": f"{notes}x/a.md"}) is False
        assert ap.names_secret({"p": "~/.config/hai"}) is True
        ap.configure_secret_paths(None)
        assert ap.names_secret({"p": f"{notes}/a.md"}) is False

    @pytest.mark.parametrize("command", [
        "cat ~/.ssh/id_ed25519",
        "cp $HOME/.aws/credentials /tmp/x",
        "cat ~/.config/gh/hosts.yml",
        "tar czf - ~/.gnupg",
        "sqlite3 ~/.mozilla/firefox/x.default/cookies.sqlite .dump",
        "cat ~/.docker/config.json",
        "cat ~/.netrc",
    ])
    def test_every_boxs_credentials_are_secret(self, home, command) -> None:
        # Asks with security.secret_paths empty.
        assert ap.names_secret({"command": command}) is True

    def test_a_neighbour_of_a_credential_store_is_not(self, home) -> None:
        neighbours = "cat ~/.sshrc ~/.config/ghostty/config"
        assert ap.names_secret({"command": neighbours}) is False
        assert ap.names_secret({"command": "cat ~/.docker/daemon.json"}) is False

    def test_code_always_asks(self) -> None:
        assert ap.always_asks("code", ap.READ) is True

    def test_myst_restart_always_asks(self) -> None:
        assert ap.always_asks("myst_restart", None) is True
        assert ap.always_asks("myst_status", None) is False


class TestSecretGate:
    def test_asks_below_every_bar_and_ignores_a_remembered_rule(
        self, store, home
    ) -> None:
        store.set_permission(
            "tool_call:shell_exec", DECISION_ALWAYS_APPROVE, approved=True
        )
        gate = _gate(store, ap.INTERACTIVE, interactive="destructive")
        assert gate.confirm(_shell_prompt("cat README.md")) is True
        assert gate.confirm(_shell_prompt("cat ~/.config/hai/tokens/cockpit")) is False
        (action,) = _all_actions(store)
        assert action.payload["secret"] is True
        assert action.payload["class"] == ap.READ

    def test_asks_sandboxed_too(self, store, home) -> None:
        gate = _gate(store, ap.SANDBOXED, sandboxed="destructive")
        assert gate.confirm(_shell_prompt("cat README.md")) is True
        assert gate.confirm(_shell_prompt("cat ~/.config/hai/x")) is False


# ---------------------------------------------------------------------------
# (4) One broker
# ---------------------------------------------------------------------------


class TestOneBroker:
    def test_no_mcp_auto_approve(self) -> None:
        from openjarvis.core.config import MCPConfig

        assert not {
            f for f in MCPConfig.__dataclass_fields__ if "approve" in f.lower()
        }
        mcp_src = "".join(p.read_text() for p in (SRC / "mcp").glob("*.py"))
        assert not re.search(r"auto_?approve", mcp_src, re.I)

    def test_only_the_tool_executor_consults_a_confirm_callback(self) -> None:
        callers = {
            str(p.relative_to(SRC))
            for p in SRC.rglob("*.py")
            if re.search(r"self\._confirm_callback\(", p.read_text())
        }
        assert callers == {"tools/_stubs.py"}

    def test_mcp_destructive_hint_lands_in_the_same_gate(self, store) -> None:
        class _Mcp(_Shell):
            @property
            def spec(self) -> ToolSpec:
                return ToolSpec(
                    name="mcp_drop", description="", requires_confirmation=True
                )

        ex = ToolExecutor(
            [_Mcp()], interactive=True,
            confirm_callback=make_confirm_callback(
                _security(autonomous="none", timeout=0.1), store=store
            ),
        )
        result = ex.execute(ToolCall(id="1", name="mcp_drop", arguments="{}"))
        assert result.success is False
        (action,) = _all_actions(store)
        assert action.payload["tool"] == "mcp_drop"


# ---------------------------------------------------------------------------
# (5) Answered from the originating channel
# ---------------------------------------------------------------------------


class TestParseAnswer:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("yes", ap.APPROVE), ("Y", ap.APPROVE), ("ok.", ap.APPROVE),
            ("always", ap.ALWAYS), ("Always allow", ap.ALWAYS),
            ("no", ap.DENY), ("Deny", ap.DENY),
            ("yes please do it", None), ("what time is it", None), ("", None),
        ],
    )
    def test_parse(self, text: str, expected) -> None:
        assert ap.parse_answer(text) == expected


class TestAnswerFromChannel:
    def _park(self, store, channel="fake", sender="alice", command="touch x"):
        gate = _gate(store, autonomous="none")

        def _lane() -> None:
            # The origin is thread-local: set on the lane's own thread, as the
            # bridge and the ChannelAgent do around the agent run.
            with ap.channel_origin(channel, sender):
                gate.confirm(_shell_prompt(command))

        t = threading.Thread(target=_lane)
        t.start()
        return _wait_pending(store), t

    def test_yes_from_the_origin_sender(self, store) -> None:
        action, t = self._park(store)
        reply = ap.answer_from_channel(
            store, channel="fake", sender="alice", text="yes"
        )
        t.join()
        assert reply == "Approved shell_exec."
        assert store.get_action(action.id).status == STATUS_APPROVED

    def test_no_denies(self, store) -> None:
        action, t = self._park(store)
        assert ap.answer_from_channel(
            store, channel="fake", sender="alice", text="no"
        ) == "Denied shell_exec."
        t.join()
        assert store.get_action(action.id).status == STATUS_DENIED

    def test_always_remembers(self, store) -> None:
        action, t = self._park(store)
        assert "Always" in ap.answer_from_channel(
            store, channel="fake", sender="alice", text="always"
        )
        t.join()
        assert store.get_permission(action.permission_key).decision == (
            DECISION_ALWAYS_APPROVE
        )

    def test_always_on_a_secret_path_approves_once(self, store, home) -> None:
        action, t = self._park(store, command="cat ~/.config/hai/x")
        assert ap.answer_from_channel(
            store, channel="fake", sender="alice", text="always"
        ) == "Approved shell_exec."
        t.join()
        assert store.get_action(action.id).status == STATUS_APPROVED
        assert store.get_permission(action.permission_key) is None

    def test_other_channel_or_sender_is_not_an_answer(self, store) -> None:
        action, t = self._park(store)
        assert ap.answer_from_channel(
            store, channel="other", sender="alice", text="yes"
        ) is None
        assert ap.answer_from_channel(
            store, channel="fake", sender="mallory", text="yes"
        ) is None
        assert store.get_action(action.id).status == "pending"
        store.update_status(action.id, STATUS_DENIED)
        t.join()

    def test_owner_answers_a_strangers_request_but_not_the_stranger(self, store):
        action, t = self._park(store, sender="stranger")
        assert ap.answer_from_channel(
            store, channel="fake", sender="stranger", text="yes", trust="unknown"
        ) is None
        assert ap.answer_from_channel(
            store, channel="fake", sender="alex", text="yes", trust="owner"
        ) == "Approved shell_exec."
        t.join()
        assert store.get_action(action.id).status == STATUS_APPROVED

    def test_nothing_parked_means_ordinary_chat(self, store) -> None:
        assert ap.answer_from_channel(
            store, channel="fake", sender="alice", text="yes"
        ) is None

    def test_origin_is_thread_local_and_cleared(self, store) -> None:
        assert ap.current_origin() is None
        with ap.channel_origin("fake", "alice"):
            assert ap.current_origin()["origin_sender"] == "alice"
            seen: list = []
            t = threading.Thread(target=lambda: seen.append(ap.current_origin()))
            t.start()
            t.join()
            assert seen == [None]
        assert ap.current_origin() is None


class TestFakeChannelThroughTheBridge:
    """A fake channel drives the server bridge end to end."""

    @pytest.fixture
    def rig(self, store, tmp_path):
        pytest.importorskip("fastapi")
        from openjarvis.channels._stubs import BaseChannel, ChannelStatus
        from openjarvis.core.config import JarvisConfig
        from openjarvis.server.channel_bridge import ChannelBridge
        from openjarvis.server.session_store import SessionStore

        class FakeChannel(BaseChannel):
            channel_id = "fake"

            def __init__(self) -> None:
                self.sent: List[Dict[str, str]] = []

            def connect(self) -> None: ...

            def disconnect(self) -> None: ...

            def send(self, channel, content, *, conversation_id="", metadata=None):
                self.sent.append({"to": channel, "content": content})
                return True

            def status(self) -> ChannelStatus:
                return ChannelStatus.CONNECTED

            def list_channels(self) -> List[str]:
                return ["fake"]

            def on_message(self, handler) -> None: ...

        cfg = JarvisConfig()
        cfg.security.enforce_tool_confirmation = True
        cfg.security.approval_timeout_seconds = 5
        cfg.security.approval_policy.enabled = True
        bus = EventBus()
        tool = _Shell()
        executor = ToolExecutor(
            [tool], bus, interactive=True,
            confirm_callback=make_confirm_callback(
                cfg.security, store=store, bus=bus, context=ap.AUTONOMOUS
            ),
        )
        system = MagicMock()
        system.config = cfg
        system.tool_executor = executor
        system.agent = None
        system.ask.side_effect = lambda q: {
            "content": f"ran={executor.execute(_call('touch x')).success}"
        }
        fake = FakeChannel()
        sessions = SessionStore(db_path=str(tmp_path / "sessions.db"))
        bridge = ChannelBridge(
            channels={"fake": fake}, session_store=sessions, bus=bus, system=system
        )
        yield bridge, fake, tool, store
        sessions.close()

    def _chat(self, bridge, sender="alice", text="please touch x"):
        out: list[str] = []
        t = threading.Thread(
            target=lambda: out.append(bridge.handle_incoming(sender, text, "fake"))
        )
        t.start()
        return t, out

    def test_card_then_yes(self, rig) -> None:
        bridge, fake, tool, store = rig
        t, out = self._chat(bridge)
        action = _wait_pending(store)
        assert fake.sent and fake.sent[0]["to"] == "alice"
        assert "Approval needed: shell_exec [write]" in fake.sent[0]["content"]
        assert bridge.handle_incoming("alice", "yes", "fake") == "Approved shell_exec."
        t.join()
        assert out == ["ran=True"] and len(tool.calls) == 1
        assert store.get_outcome(action.id)["success"] is True

    def test_no(self, rig) -> None:
        bridge, fake, tool, store = rig
        t, out = self._chat(bridge)
        _wait_pending(store)
        assert bridge.handle_incoming("alice", "no", "fake") == "Denied shell_exec."
        t.join()
        assert out == ["ran=False"] and tool.calls == []

    def test_a_bystander_cannot_answer(self, rig) -> None:
        bridge, fake, tool, store = rig
        t, out = self._chat(bridge)
        action = _wait_pending(store)
        # Identity is off: only the sender who opened the lane may answer, so
        # mallory's "yes" is ordinary chat — which itself parks a second call.
        t2, out2 = self._chat(bridge, sender="mallory", text="yes")
        time.sleep(0.2)
        assert store.get_action(action.id).status == "pending"
        assert bridge.handle_incoming("alice", "no", "fake") == "Denied shell_exec."
        for a in store.list_pending():
            store.update_status(a.id, STATUS_DENIED)
        t.join()
        t2.join()
        assert out == ["ran=False"] and tool.calls == []

    def test_store_for_finds_the_lane_store(self, rig) -> None:
        bridge, fake, tool, store = rig
        assert store_for(bridge._system.tool_executor) is store
