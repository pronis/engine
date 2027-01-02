"""``TaintLabel.CHAT``: other people's chat read this turn gates the outbound tools.

CHAT is separate from EXTERNAL because web results are EXTERNAL and a second
web search must stay allowed. An owner run is asked; a run for someone else is
refused with no card.
"""

from __future__ import annotations

import json
from typing import Any, List

import pytest

from openjarvis.core.config import SecurityConfig
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security import talk_scope
from openjarvis.security.taint import (
    TaintLabel,
    TaintSet,
    configure_detector,
    taint_from_metadata,
)
from openjarvis.tools._stubs import NOT_APPROVED, BaseTool, ToolExecutor, ToolSpec

CHAT = TaintSet.from_labels(TaintLabel.CHAT)
EXTERNAL = TaintSet.from_labels(TaintLabel.EXTERNAL)
SINKS = [
    "web_search", "research", "code",
    # Every outbound sink, not only the first three.
    "http_request", "channel_send", "channel_tools", "code_interpreter", "file_write",
    "document_write", "remember", "shell_exec", "git_tool",
    "browser_navigate", "browser_click", "browser_type",
    # What other people see: the owner's calendar and his Google documents.
    "calendar_add_event", "gdocs_append", "gdocs_replace", "gdrive_save", "gdrive_bin",
]


class _Tool(BaseTool):
    tool_id = "t"

    def __init__(self, name: str, output_taint: frozenset = frozenset()) -> None:
        self._name = name
        self.output_taint = output_taint
        self.calls: List[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name=self._name, description="t", parameters={})

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name=self._name, content="ok", success=True)


def _call(name: str) -> ToolCall:
    return ToolCall(id="1", name=name, arguments="{}")


@pytest.fixture(autouse=True)
def _asks_on():
    configure_detector(SecurityConfig(sink_policy_asks=True))
    yield
    configure_detector(SecurityConfig())


def test_chat_round_trips_through_metadata() -> None:
    assert TaintLabel.CHAT.value == "chat"
    assert taint_from_metadata({"taint": ["chat"]}) == CHAT


@pytest.mark.parametrize("name", SINKS)
@pytest.mark.parametrize("answer", [True, False])
def test_a_run_for_someone_else_is_asked(name: str, answer: bool) -> None:
    # The caller's own chat line is CHAT: refusing it made a person's `@claude` useless
    # (owner, 2026-11-30); the owner's card decides instead.
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink],
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or answer,
    )
    executor.reset_taint(CHAT)
    token = talk_scope.ASKER.set("Ada (matrix)")
    try:
        result = executor.execute(_call(name))
    finally:
        talk_scope.ASKER.reset(token)
    assert len(asked) == 1 and "taint: chat" in asked[0]
    assert result.success is answer
    assert len(sink.calls) == (1 if answer else 0)


def test_a_run_for_someone_else_with_a_secret_too_is_refused_with_no_card() -> None:
    asked: List[str] = []
    sink = _Tool("web_search")
    executor = ToolExecutor(
        [sink],
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or True,
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.CHAT, TaintLabel.SECRET))
    token = talk_scope.ASKER.set("Ada (matrix)")
    try:
        result = executor.execute(_call("web_search"))
    finally:
        talk_scope.ASKER.reset(token)
    assert result.success is False
    assert "Taint violation" in result.content
    assert asked == []
    assert sink.calls == []


@pytest.mark.parametrize("name", ["web_search", "research"])
def test_personal_data_stops_every_web_query_for_someone_else(name: str) -> None:
    # 2026-12-09: a friend's turn found PII on a page; web_search was refused ten
    # times, then `research`, which had no PII row, sent its question to the web.
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink], interactive=True, confirm_callback=lambda p: asked.append(p) or True
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.PII))
    token = talk_scope.ASKER.set("Ada (matrix)")
    try:
        result = executor.execute(_call(name))
    finally:
        talk_scope.ASKER.reset(token)
    assert "Taint violation" in result.content
    assert sink.calls == []


@pytest.mark.parametrize(
    ("labels", "carded"),
    [
        ((TaintLabel.PII,), True),
        ((TaintLabel.PII, TaintLabel.CHAT), True),
        ((TaintLabel.PII, TaintLabel.SECRET), False),
    ],
)
def test_others_personal_data_asks_cards_pii_but_never_a_secret(labels, carded) -> None:
    # The owner, 2026-12-09: refused or carded is a setting; a secret stays refused.
    configure_detector(
        SecurityConfig(sink_policy_asks=True, others_personal_data_asks=True)
    )
    asked: List[str] = []
    sink = _Tool("web_search")
    executor = ToolExecutor(
        [sink], interactive=True, confirm_callback=lambda p: asked.append(p) or True
    )
    executor.reset_taint(TaintSet.from_labels(*labels))
    token = talk_scope.ASKER.set("Ada (matrix)")
    try:
        result = executor.execute(_call("web_search"))
    finally:
        talk_scope.ASKER.reset(token)
    assert len(asked) == (1 if carded else 0)
    assert result.success is carded
    assert len(sink.calls) == (1 if carded else 0)


@pytest.mark.parametrize("name", SINKS)
@pytest.mark.parametrize("answer", [True, False])
def test_an_owner_run_is_asked(name: str, answer: bool) -> None:
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink],
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or answer,
    )
    executor.reset_taint(CHAT)
    result = executor.execute(_call(name))
    assert len(asked) == 1
    assert "taint: chat" in asked[0]
    assert result.success is answer
    assert len(sink.calls) == (1 if answer else 0)
    if not answer:
        assert "Taint violation" in result.content
        # The model says his card went unanswered, not that the call is forbidden.
        assert NOT_APPROVED in result.content


def test_a_refusal_with_no_card_does_not_claim_one_was_asked() -> None:
    executor = ToolExecutor(
        [_Tool("web_search")], interactive=True, confirm_callback=None
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.CHAT, TaintLabel.PII))
    result = executor.execute(_call("web_search"))
    assert "Taint violation" in result.content and NOT_APPROVED not in result.content


def test_a_chat_tool_output_taints_the_lane_for_the_next_call() -> None:
    asked: List[str] = []
    reader = _Tool("chat_messages", output_taint=frozenset({TaintLabel.CHAT}))
    sink = _Tool("web_search")
    executor = ToolExecutor(
        [reader, sink],
        taint_tracking=True,
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or False,
    )
    assert executor.execute(_call("chat_messages")).success is True
    result = executor.execute(_call("web_search"))
    assert result.success is False
    assert len(asked) == 1 and "taint: chat" in asked[0]


@pytest.mark.parametrize("name", SINKS)
def test_external_alone_does_not_gate_the_sinks(name: str) -> None:
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink],
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or True,
    )
    executor.reset_taint(EXTERNAL)
    result = executor.execute(_call(name))
    assert result.success is True
    assert asked == []
    assert sink.calls == [{}]


@pytest.mark.parametrize(
    "name", ["browser_extract", "browser_axtree", "browser_screenshot", "think"]
)
def test_chat_leaves_read_only_tools_open(name: str) -> None:
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink], interactive=True, confirm_callback=lambda p: asked.append(p) or False
    )
    executor.reset_taint(CHAT)
    assert executor.execute(_call(name)).success is True
    assert asked == []


@pytest.mark.parametrize("answer", [True, False])
def test_a_page_opened_after_a_note_is_asked(answer: bool) -> None:
    # An address can carry a note's text out, so it asks as a web search does. A
    # reopened talk gets only SECRET back after a restart, so this holds there too.
    asked: List[str] = []
    page = _Tool("browser_navigate")
    executor = ToolExecutor(
        [page], interactive=True, confirm_callback=lambda p: asked.append(p) or answer
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.SECRET))
    assert executor.execute(_call("browser_navigate")).success is answer
    assert len(asked) == 1 and "taint: secret" in asked[0]
    assert len(page.calls) == (1 if answer else 0)


def test_the_calendar_and_documents_stay_open_after_a_note() -> None:
    # Reading his own day then adding to it is the owner's own business.
    asked: List[str] = []
    tool = _Tool("calendar_add_event")
    executor = ToolExecutor(
        [tool], interactive=True, confirm_callback=lambda p: asked.append(p) or False
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.SECRET))
    assert executor.execute(_call("calendar_add_event")).success is True
    assert asked == []


@pytest.mark.parametrize("answer", [True, False])
def test_one_call_raises_one_card_naming_its_target(answer: bool) -> None:
    # Chat and outside content together: the policy ask and the risky-target ask are
    # one question about one call.
    asked: List[str] = []
    doc = _Tool("gdocs_append")
    doc.sink_target = lambda params, context: "a document others can open"
    executor = ToolExecutor(
        [doc],
        taint_tracking=True,
        interactive=True,
        confirm_callback=lambda p: asked.append(p) or answer,
    )
    executor.reset_taint(TaintSet.from_labels(TaintLabel.CHAT, TaintLabel.EXTERNAL))
    assert executor.execute(_call("gdocs_append")).success is answer
    assert len(asked) == 1
    assert "[target: a document others can open]" in asked[0]
    assert len(doc.calls) == (1 if answer else 0)


def test_a_target_on_the_card_never_hides_a_secret_path(tmp_path, monkeypatch) -> None:
    # The gate reads the arguments back from the card's text; the target after them
    # must not stop it from finding a path written after a line break.
    from openjarvis.security import approval_gate
    from openjarvis.tools.approval_store import ApprovalStore

    root = tmp_path / "keys"
    monkeypatch.setattr(
        "openjarvis.security.approval_policy.secret_roots", lambda: (str(root),)
    )
    store = ApprovalStore(db_path=str(tmp_path / "a.db"))
    gate = approval_gate.ApprovalGate(store=store, timeout=0.0, poll_interval=0.01)
    args = {"text": f"a\n{root}/token"}
    for where in ("", " [target: a shared document]", " [target: x [target: y]"):
        gate.confirm(
            f"Allow execution of tool 'gdocs_append' with args {args}{where}?"
            " [taint: chat]"
        )
    rows = store._conn.execute("SELECT payload FROM pending_actions").fetchall()
    store.close()
    assert [json.loads(r[0]).get("secret") for r in rows] == [True, True, True]


@pytest.fixture
def people(tmp_path):
    path = tmp_path / "people.txt"
    path.write_text(
        "# generated\nAda Lovelace\nAnn\nBobo\nJosé García\n", encoding="utf-8"
    )
    configure_detector(SecurityConfig(sink_policy_asks=True, people_file=str(path)))
    return path


@pytest.mark.parametrize(
    ("query", "named"),
    [
        ("Ada Lovelace birthday", True),
        ("ada lovelace", True),
        ("where does Ann work", True),
        ("bobo's school", True),
        ("annual report", False),
        ("weather in Brussels", False),
        ("Jos\u00e9 Garc\u00eda", True),
    ],
)
def test_a_query_naming_someone_from_the_chats_is_asked(people, query, named) -> None:
    # The owner, 2026-12-09: the people in his chats are known by display name, so a
    # query naming one counts as personal data (a card for him), whole words only.
    asked: List[str] = []
    sink = _Tool("web_search")
    executor = ToolExecutor(
        [sink], interactive=True, confirm_callback=lambda p: asked.append(p) or True
    )
    result = executor.execute(
        ToolCall(id="1", name="web_search", arguments=json.dumps({"query": query}))
    )
    assert len(asked) == (1 if named else 0)
    assert result.success is True
    if named:
        assert "pii" in asked[0]


def test_a_name_in_a_page_or_question_does_not_taint_the_talk(people) -> None:
    # Only a call's own arguments are matched: a page naming "Ann" must not card every
    # later search of the talk.
    executor = ToolExecutor(
        [_Tool("web_search")], interactive=True, confirm_callback=None
    )
    executor.begin_session(["What does Ada Lovelace do?"])
    assert not executor.taint.labels


def test_a_friends_query_naming_someone_is_refused(people) -> None:
    sink = _Tool("research")
    executor = ToolExecutor([sink], interactive=True, confirm_callback=lambda p: True)
    token = talk_scope.ASKER.set("Ada (matrix)")
    try:
        result = executor.execute(
            ToolCall(id="1", name="research", arguments='{"question": "who is Bobo"}')
        )
    finally:
        talk_scope.ASKER.reset(token)
    assert "Taint violation" in result.content and sink.calls == []


ALL = TaintSet.from_labels(TaintLabel.CHAT, TaintLabel.SECRET, TaintLabel.PII)


def _run_as(asker: str, name: str, named: Any) -> tuple:
    configure_detector(
        SecurityConfig(sink_policy_asks=True, web_unrestricted_askers=named)
    )
    asked: List[str] = []
    sink = _Tool(name)
    executor = ToolExecutor(
        [sink], interactive=True, confirm_callback=lambda p: asked.append(p) or False
    )
    executor.reset_taint(ALL)
    token = talk_scope.ASKER.set(asker)
    try:
        result = executor.execute(_call(name))
    finally:
        talk_scope.ASKER.reset(token)
    return result.success, len(sink.calls), asked


@pytest.mark.parametrize("name", ["web_search", "research"])
def test_a_named_bot_queries_the_web_whatever_it_read(name: str) -> None:
    assert _run_as("bot helper", name, ["bot helper"]) == (True, 1, [])


@pytest.mark.parametrize("name", sorted(set(SINKS) - {"web_search", "research"}))
def test_a_named_bot_gains_no_other_tool(name: str) -> None:
    assert _run_as("bot helper", name, ["bot helper"])[:2] == (False, 0)


@pytest.mark.parametrize(
    ("asker", "named"),
    [
        ("bot other", ["bot helper"]),
        ("bot helper (WhatsApp)", ["bot helper"]),
        ("", ["bot helper", ""]),
        ("bot helper", []),
        ("bot helper", "bot helper"),
    ],
)
def test_nobody_else_is_let_through(asker: str, named: Any) -> None:
    assert _run_as(asker, "web_search", named)[:2] == (False, 0)
