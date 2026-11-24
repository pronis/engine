"""A search tool runs at most `search_budget` times in one turn, with no warning first.

On the local model, a search for something absent was retried 5 to 7 times with new
wordings, and one turn ran 22 searches and reads in 52 minutes (tool_live_eval,
2026-11-24).
"""

from __future__ import annotations

import json

import pytest

from openjarvis.agents.loop_guard import LoopGuard, LoopGuardConfig, is_search_tool


def _search(guard: LoopGuard, tool: str, n: int):
    calls = [json.dumps({"query": f"words {i}"}) for i in range(n)]
    return [guard.check_call(tool, args) for args in calls]


def test_the_fourth_search_with_one_tool_is_refused_and_says_what_to_do() -> None:
    guard = LoopGuard(LoopGuardConfig())
    verdicts = _search(guard, "vault_find", 4)
    assert [v.blocked for v in verdicts] == [False, False, False, True]
    reason = verdicts[3].reason
    assert "vault_find" in reason and "3 times" in reason
    assert "did not run" in reason and "not found" in reason


def test_each_search_tool_has_its_own_budget() -> None:
    guard = LoopGuard(LoopGuardConfig())
    assert not any(v.blocked for v in _search(guard, "vault_find", 3))
    assert not any(v.blocked for v in _search(guard, "gmail_search_emails", 3))


def test_a_tool_that_is_not_a_search_keeps_running() -> None:
    guard = LoopGuard(LoopGuardConfig())
    calls = [json.dumps({"path": f"n{i}.md"}) for i in range(5)]
    verdicts = [guard.check_call("vault_read", args) for args in calls]
    assert not any(v.blocked for v in verdicts)


def test_a_new_turn_starts_with_a_full_budget() -> None:
    guard = LoopGuard(LoopGuardConfig())
    _search(guard, "web_search", 3)
    guard.reset()
    assert not any(v.blocked for v in _search(guard, "web_search", 3))


def test_a_budget_of_zero_switches_the_cap_off() -> None:
    guard = LoopGuard(LoopGuardConfig(search_budget=0))
    assert not any(v.blocked for v in _search(guard, "vault_find", 6))


@pytest.mark.parametrize(
    ("name", "search"),
    [
        ("web_search", True),
        ("gmail_search_emails", True),
        ("gdrive_search_files", True),
        ("contacts_find", True),
        ("vault_find", True),
        ("knowledge_search", True),
        ("docs", True),
        ("search", True),
        ("tool_search", False),
        ("research", False),
        ("research_private", False),
        ("vault_read", False),
        ("contacts_get_info", False),
    ],
)
def test_which_tools_count_as_searches(name: str, search: bool) -> None:
    assert is_search_tool(name) is search


def test_the_agent_reads_the_budget_from_the_engine_config(monkeypatch) -> None:
    from openjarvis.agents import _stubs
    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.agent.search_budget = 2
    monkeypatch.setattr(_stubs, "load_config", lambda: cfg)
    assert _stubs.loop_guard_config_from_engine().search_budget == 2
