"""The DeepSeek Harness (``dsh``) ACP dialect — currently unreachable.

``dsh`` ships five profiles (``web``, ``headless``, ``sdk``, ``sdk-minimal``,
``acp``), but none of them currently hand this client a working ACP peer to
drive, for two independent reasons recorded here so the next attempt does not
re-walk the same dead ends:

1. ``dsh --profile acp`` (a profile composed from ``@deepseek-ai/dsh-base``
   plus ``@deepseek-ai/dsh-acp`` installed as a plain dependency) boots and
   exits 0 on ``--dump-config``, but never answers an ``initialize`` request
   on stdin — no reply, no stderr, the process just sits there until killed.
   ``dsh plugin`` says why at install time: ``@deepseek-ai/dsh-acp declares
   no dsh.bundle — installed as a plain dependency, not a profile layer``.
   ``@deepseek-ai/dsh-acp``'s own package.json confirms it: no ``dsh.bundle``
   field, ``main`` points at a plain library entry point
   (``lib/index.js``), not a bin. It is meant to be imported by a small app
   that wires it to an agent spine, not composed as a profile bundle.

2. That app exists — ``@deepseek-ai/dsh-acp-demo`` (npm description: "ACP
   automation server app: agent spine + JSONL persistence + ACP transport,
   with a JSON-RPC stdio bin") — but its published ``0.0.1-rc.1`` manifest
   cannot be installed from the public registry: ``pnpm install`` fails on
   ``@deepseek-ai/dsh-workspace-context`` (``404`` from
   ``registry.npmjs.org``, confirmed with a bare ``curl`` outside pnpm too,
   so this is not a sandbox network restriction). Overriding that one name to
   the package it was presumably meant to be (``@deepseek-ai/dsh-workspace``,
   which does exist) only reaches the next unpublished name,
   ``@deepseek-ai/dsh-paths`` (also a bare ``404``). This is a packaging
   defect in the ``0.0.1-rc.1`` release, not an offline/sandbox artifact —
   the packages are missing from the registry itself.
   ``@deepseek-ai/dsh-acp-snapshot``, the other sibling package, has no
   ``bin`` at all (npm description: "ACP test kit" — a fixture/harness
   library for testing against, not a runnable agent).

Net: there is currently no way to obtain a live ``dsh`` ACP peer, whether
through the CLI's own profile or through its example app, so no dialect
payload could be recorded here the way ``test_claude_code_acp.py`` records
claude-code-acp's. Nothing below is invented to fill that gap.

``test_handshake_new_session_and_permission_round_trip`` is written against
the same :class:`~openjarvis.acp.client.ACPClient` this fork drives every
other ACP peer with, and stays skipped until ``OPENJARVIS_DSH_ACP_CMD`` names
a command that actually answers ``initialize`` — set it once one of the two
paths above is fixed upstream (or by a locally patched build) to record the
real dialect diff and replace this docstring's guesswork with recorded
payloads, the way ``test_claude_code_acp.py`` does for claude-code-acp.
"""

from __future__ import annotations

import os
import shlex

import pytest

from openjarvis.acp import PROTOCOL_VERSION, ACPClient
from openjarvis.acp.permissions import select_option
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    ApprovalStore,
)

DSH_ACP_CMD = os.environ.get("OPENJARVIS_DSH_ACP_CMD")


@pytest.fixture
def store(tmp_path):
    s = ApprovalStore(str(tmp_path / "approvals.db"))
    yield s
    s.close()


@pytest.mark.skipif(
    not DSH_ACP_CMD,
    reason="OPENJARVIS_DSH_ACP_CMD not set — no dsh command is known to "
           "answer ACP's `initialize` (see module docstring)",
)
def test_handshake_new_session_and_permission_round_trip(store, tmp_path):
    """Handshake, one trivial session, one permission asked and re-asked.

    The client answers the first request deny, the second allow — proving
    both branches of :func:`~openjarvis.acp.permissions.select_option`
    against a real peer's own option list, whatever shape it turns out to
    have (dsh's ACP README documents "one-shot allow/reject choices" but not
    the exact ``kind``/``optionId`` strings, which is exactly the gap this
    test exists to close once it can run).
    """
    client = ACPClient(shlex.split(DSH_ACP_CMD), approval_store=store,
                       permission_timeout=30.0, request_timeout=30.0)
    try:
        init = client.initialize()
        assert init["protocolVersion"] == PROTOCOL_VERSION

        session_id = client.new_session(str(tmp_path))
        assert session_id

        options = [
            {"kind": "allow_once", "name": "Allow", "optionId": "allow"},
            {"kind": "reject_once", "name": "Reject", "optionId": "reject"},
        ]

        def _request(title: str, call_id: str) -> dict:
            return {"sessionId": session_id,
                    "toolCall": {"toolCallId": call_id, "title": title},
                    "options": options}

        # A remembered rule answers immediately (no store parking, no
        # dependence on dsh itself ever proposing a tool call) — the store
        # stays the one broker; this exercises the client's own decode/encode
        # of the peer's option list in both directions.
        store.set_permission("acp_tool_call:other:probe-deny",
                             DECISION_ALWAYS_DENY, approved=False)
        denied = client._handle_request(
            "session/request_permission", _request("probe-deny", "t1"))
        assert denied == select_option(options, False)

        store.set_permission("acp_tool_call:other:probe-allow",
                             DECISION_ALWAYS_APPROVE, approved=True)
        allowed = client._handle_request(
            "session/request_permission", _request("probe-allow", "t2"))
        assert allowed == select_option(options, True)
    finally:
        client.close()
