"""REST endpoints for the proactive-agent approval queue.

``POST /v1/policy/decide`` (``security.policy_decide_endpoint``, default off =
upstream) opens the same queue to an agent that runs outside this process: a
coding agent's pre-tool hook describes one proposed call and is answered
``allow`` / ``deny`` / ``ask`` by the policy already in the tree — no second
classifier, no second escalation rule. ``ask`` parks a ``PendingAction``
exactly as the ACP bridge does and returns its id; the caller polls
``GET /v1/approvals/<id>`` rather than the endpoint blocking on an answer.

``GET /v1/policy``, ``POST /v1/policy/rules`` and ``POST /v1/policy/bar``,
behind the same flag, are that gate's owner-facing side: what an outside
agent is judged against, and the two things that change it. The writes answer
only a principal named in ``security.policy_write_principals``, because the
agent being gated authenticates too.

``POST /v1/approvals``, behind the same flag, parks a permission prompt an
agent is *already* showing its owner (Claude Code's ``PermissionRequest``
hook), so the owner can answer it away from that terminal. Nothing classifies
it: the agent's own rules decided to ask, and this only relays the question.
The principal that parked such a row may withdraw it but never answer it, and
a denial may carry the owner's ``message`` back to the agent in the payload.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from openjarvis.acp.policy import classify_request, tier_for
from openjarvis.core.config import get_config_path
from openjarvis.security.approval_gate import ACTION_TYPE as TOOL_CALL
from openjarvis.security.approval_gate import model_consent_approvers
from openjarvis.security.approval_policy import (
    ALWAYS_ASK,
    AUTONOMOUS,
    CLASSES,
    CONTEXTS,
    DESTRUCTIVE,
    NETWORK,
    NONE,
    READ,
    WRITE,
    auto_approved,
    classify_tool_call,
    names_secret,
    threshold,
)
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    DECISION_ALWAYS_DENY,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    TIER_HIGH,
    ApprovalStore,
    PendingAction,
)

try:
    from fastapi import APIRouter, Body, HTTPException, Request
except ImportError:
    raise ImportError("fastapi is required for approval routes")

logger = logging.getLogger(__name__)

router = APIRouter()

# Singleton that shares the same DB file as ProactiveAgent (WAL mode is safe)
_store: Optional[ApprovalStore] = None


def _get_store() -> ApprovalStore:
    global _store
    if _store is None:
        from openjarvis.tools.proactive_tools import get_store

        _store = get_store()
    return _store


def _serialize(action: PendingAction) -> Dict[str, Any]:
    return {
        "id": action.id,
        "action_type": action.action_type,
        "description": action.description,
        "payload": action.payload,
        "permission_key": action.permission_key,
        "tier": action.tier,
        "status": action.status,
        "created_at": action.created_at,
        "expires_at": action.expires_at,
    }


@router.get("/v1/approvals/pending")
async def list_pending_approvals() -> Dict[str, Any]:
    store = _get_store()
    store.expire_stale()
    actions = store.list_pending()
    return {"actions": [_serialize(a) for a in actions], "count": len(actions)}


def _resolve_model_consent(store: ApprovalStore, action_id: str, status: str) -> None:
    if not store.resolve_pending(action_id, status):
        raise HTTPException(
            status_code=409, detail="Model consent is no longer pending",
        )


@router.post("/v1/approvals/{action_id}/approve")
async def approve_action(
    request: Request,
    action_id: str,
    body: Optional[Dict[str, Any]] = Body(default=None),
) -> Dict[str, Any]:
    """Approve once; ``{"always": true}`` also remembers the tool as allowed.

    The gate reads permission_memory on every call, so the rule applies to
    the next call without a restart. On an outside agent's parked call,
    "always" is a rule write and needs a policy writer; the principal that
    parked the row may not answer it at all (its terminal withdraws instead).
    """
    store = _get_store()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    _refuse_own_row(request, action)
    _require_always_ask_approver(request, action)
    always = bool(body and body.get("always"))
    if action.model_consent:
        if always:
            raise HTTPException(
                status_code=422, detail="Model consent cannot be a standing permission",
            )
        _resolve_model_consent(store, action_id, STATUS_APPROVED)
        return {"status": "approved", "id": action_id, "always": False}
    if always and action.action_type == RELAY_ACTION_TYPE:
        # The agent that asked keeps its own rules; a rule written here would
        # be read by nothing and look like it had been granted.
        raise HTTPException(
            status_code=422,
            detail="a relayed prompt is answered once; its agent keeps its own rules",
        )
    if always and action.payload.get("secret"):
        # Its rule would be the plain one for the tool and class, so it would
        # allow every other call of that kind, and never this one.
        raise HTTPException(
            status_code=422,
            detail="a call naming a secret path is answered once",
        )
    if always and action.action_type == POLICY_ACTION_TYPE:
        _require_writer(request)
    if always:
        store.set_permission(
            action.permission_key, DECISION_ALWAYS_APPROVE, approved=True
        )
    store.update_status(action_id, STATUS_APPROVED)
    logger.info("Action %s approved via UI (always=%s)", action_id, always)
    return {"status": "approved", "id": action_id, "always": always}


@router.post("/v1/approvals/{action_id}/deny")
async def deny_action(
    request: Request,
    action_id: str,
    body: Optional[Dict[str, Any]] = Body(default=None),
) -> Dict[str, Any]:
    """Deny; ``{"message": "..."}`` tells the agent what to do instead."""
    store = _get_store()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    _refuse_own_row(request, action)
    if action.model_consent:
        _resolve_model_consent(store, action_id, STATUS_DENIED)
        return {"status": "denied", "id": action_id, "message": ""}
    message = str((body or {}).get("message") or "").strip()[:MESSAGE_MAX]
    if message:
        # Before the status: a poller that sees "denied" must already see why.
        store.annotate(action_id, message=message)
    store.update_status(action_id, STATUS_DENIED)
    logger.info("Action %s denied via UI", action_id)
    return {"status": "denied", "id": action_id, "message": message}


# ---------------------------------------------------------------------------
# POST /v1/approvals — a prompt another agent is already asking, relayed
# ---------------------------------------------------------------------------

#: Action type of a relayed permission prompt.
RELAY_ACTION_TYPE = "agent_permission_prompt"

#: The owner's message on a denial, capped: it is read back into an agent's
#: context, and a paste of a whole file there is not a message.
MESSAGE_MAX = 2000


#: A tmux session name as the cockpit makes them (`hai-claude-2`).
_TERMINAL = re.compile(r"[A-Za-z0-9._-]{1,64}")


def _terminal_of(body: Mapping[str, Any]) -> Dict[str, str]:
    """The cockpit tab the asking agent says it runs in, if well formed.

    Taken on the agent's word: it only decides which tab, once shown, marks
    the approval seen in the cockpit, never who may answer it.
    """
    terminal = body.get("terminal")
    if isinstance(terminal, str) and _TERMINAL.fullmatch(terminal):
        return {"terminal": terminal}
    return {}


#: A relayed prompt's preview, capped: room for a chat message and its recipient.
PREVIEW_MAX = 4000


def _preview_of(body: Mapping[str, Any]) -> Dict[str, str]:
    """What the call will do in words, when the raw arguments hide it.

    A chat send names a text file, not its text; the asking agent's hook reads
    the file and says what goes out to whom. Taken on the agent's word, like the
    tab: the card shows the arguments beside it, so a preview that disagrees with
    the command is there to be seen.
    """
    preview = body.get("preview")
    if isinstance(preview, str) and preview.strip():
        return {"preview": preview.strip()[:PREVIEW_MAX]}
    return {}


def _raised_by(action: PendingAction) -> Optional[str]:
    """The principal that parked a relayed prompt or an outside agent's call."""
    if action.action_type == RELAY_ACTION_TYPE:
        return action.payload.get("agent")
    if action.action_type == POLICY_ACTION_TYPE:
        return action.payload.get("principal")
    return None


def _refuse_own_row(request: Request, action: PendingAction) -> None:
    """A parked row is answered by the owner, never by the principal that raised
    it: an agent can read its own token off its environment."""
    raiser = _raised_by(action)
    caller = getattr(request.state, "principal", None)
    if caller is not None and caller == raiser:
        raise HTTPException(
            status_code=403,
            detail=f"principal {caller!r} raised this prompt and may not answer it",
        )


def _require_always_ask_approver(request: Request, action: PendingAction) -> None:
    """Only a named principal can approve always-ask, secret, or model consent cards.

    Its row records no raiser, so ``_refuse_own_row`` cannot stop the chat that
    parked it, nor any other token holder, from approving it; a denial needs no
    such check. ``security.always_ask_approvers``: empty is nobody.
    """
    always_ask = (
        action.action_type == TOOL_CALL and action.payload.get("tool") in ALWAYS_ASK
    )
    model_consent = action.model_consent
    if not (model_consent or always_ask or action.payload.get("secret")):
        return
    config = getattr(request.app.state, "config", None)
    security = getattr(config, "security", None)
    approvers = (
        model_consent_approvers(security) if model_consent
        else getattr(security, "always_ask_approvers", None) or []
    )
    caller = getattr(request.state, "principal", None)
    if not caller or caller not in approvers:
        if model_consent:
            raise HTTPException(
                status_code=403,
                detail="Only a configured approver may approve private model sharing",
            )
        raise HTTPException(
            status_code=403,
            detail=f"principal {caller!r} may not approve an always-ask tool; "
            "[security] always_ask_approvers names who may",
        )


@router.post("/v1/approvals")
async def relay_permission_prompt(
    request: Request, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """``{"tool": ..., "input": {...}}`` in; the parked row's id and poll path out.

    The row is attributed to the authenticated caller, never to anything the
    body claims, because the card the owner reads says who is asking.
    """
    _require_enabled(request)
    caller = getattr(request.state, "principal", None)
    if not caller:
        raise HTTPException(
            status_code=403,
            detail="a relayed prompt needs an authenticated caller to attribute it to",
        )
    body = body or {}
    tool = str(body.get("tool") or "").strip()
    if not tool:
        raise HTTPException(status_code=422, detail="`tool` is required")
    tool_input = body.get("input")
    if tool_input is not None and not isinstance(tool_input, dict):
        raise HTTPException(status_code=422, detail="`input` must be an object")
    action = _get_store().queue_action(
        action_type=RELAY_ACTION_TYPE,
        description=f"{caller} asks to run {tool}",
        payload={"agent": caller, "tool": tool, "arguments": tool_input or {},
                 **_terminal_of(body), **_preview_of(body)},
        permission_key=f"{RELAY_ACTION_TYPE}:{tool}",
        tier=TIER_HIGH,
        ttl_hours=1,
    )
    logger.info("relayed %s prompt from %r as %s", tool, caller, action.id)
    return {"action_id": action.id, "poll": f"/v1/approvals/{action.id}"}


@router.post("/v1/approvals/{action_id}/withdraw")
async def withdraw_relay(request: Request, action_id: str) -> Dict[str, Any]:
    """The agent that raised a row got its answer elsewhere (its own terminal);
    take the card down."""
    _require_enabled(request)
    store = _get_store()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    caller = getattr(request.state, "principal", None)
    if caller is None or caller != _raised_by(action):
        raise HTTPException(
            status_code=403, detail="only the agent that raised a prompt withdraws it"
        )
    if action.status == STATUS_PENDING:
        store.update_status(action_id, STATUS_EXPIRED)
    return {"status": store.get_action(action_id).status, "id": action_id}


# ---------------------------------------------------------------------------
# POST /v1/policy/decide — the queue, opened to an agent outside this process
# ---------------------------------------------------------------------------

#: Action type of a parked external-agent call, and the root of its keys.
POLICY_ACTION_TYPE = "agent_tool_call"

_OFF_DETAIL = (
    "Not found — set [security] policy_decide_endpoint = true to enable "
    "the external-agent policy endpoint."
)


def _endpoint_enabled(request: Request) -> bool:
    """Whether ``security.policy_decide_endpoint`` is really on for this app.

    A router mounted without a ``JarvisConfig`` on ``app.state`` — a test app,
    or an embedder that never loaded one — is off, which is upstream.
    """
    config = getattr(request.app.state, "config", None)
    security = getattr(config, "security", None)
    return getattr(security, "policy_decide_endpoint", False) is True


def _require_enabled(request: Request) -> None:
    if not _endpoint_enabled(request):
        raise HTTPException(status_code=404, detail=_OFF_DETAIL)


def _require_writer(request: Request) -> str:
    """The caller's principal, if ``security.policy_write_principals`` names it.

    Unauthenticated, unnamed, or an empty list: 403. Nobody is the default.
    """
    config = getattr(request.app.state, "config", None)
    security = getattr(config, "security", None)
    writers = getattr(security, "policy_write_principals", None) or []
    caller = getattr(request.state, "principal", None)
    if not caller or caller not in writers:
        raise HTTPException(
            status_code=403,
            detail=f"principal {caller!r} may not change the agent policy; "
            "[security] policy_write_principals names who may",
        )
    return caller


def classify_proposal(tool: str, tool_input: Any) -> str:
    """Class of one proposed call from an external agent.

    An external agent does not name its shell tool ``shell_exec`` — omp calls
    it ``bash`` — so a call carrying a ``command`` is judged by that command,
    through the same ``classify_request`` the ACP bridge uses for an
    ``execute`` request. Anything else falls back to the tool-name map.
    """
    command = tool_input.get("command") if isinstance(tool_input, Mapping) else None
    if isinstance(command, str) and command.strip():
        return classify_request(
            {"toolCall": {"kind": "execute", "rawInput": tool_input}}
        )
    return classify_tool_call(tool, tool_input)


@router.get("/v1/approvals/{action_id}")
async def get_approval(request: Request, action_id: str) -> Dict[str, Any]:
    """How one parked request was answered — what a ``decide`` caller polls."""
    _require_enabled(request)
    store = _get_store()
    store.expire_stale()
    action = store.get_action(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    return _serialize(action)


@router.post("/v1/policy/decide")
async def decide_tool_call(
    request: Request, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """Classify one proposed tool call and rule on it.

    ``{"tool": ..., "input": {...}, "context": ..., "agent": ...}`` in;
    ``allow`` / ``deny`` / ``ask`` out. Nothing blocks here: above the bar the
    call parks and the caller polls ``GET /v1/approvals/<id>``.
    """
    _require_enabled(request)
    body = body or {}
    tool = str(body.get("tool") or "").strip()
    if not tool:
        raise HTTPException(status_code=422, detail="`tool` is required")
    tool_input = body.get("input")
    if tool_input is not None and not isinstance(tool_input, dict):
        raise HTTPException(status_code=422, detail="`input` must be an object")
    context = str(body.get("context") or AUTONOMOUS)
    if context not in CONTEXTS:
        raise HTTPException(
            status_code=422,
            detail=f"`context` must be one of {', '.join(CONTEXTS)}",
        )
    agent = str(body.get("agent") or "")
    caller = getattr(request.state, "principal", None)

    cls = classify_proposal(tool, tool_input or {})
    policy = getattr(request.app.state.config.security, "approval_policy", None)
    # A call naming a secret path asks in every context: no bar and no
    # remembered "always" allows it; a remembered deny still refuses it.
    secret = names_secret(tool_input)
    if not secret and auto_approved(policy, context, cls):
        return {"decision": "allow", "class": cls}

    # Coarse then fine, as the ACP bridge checks them: an "always" answered on
    # `bash` covers every class of bash call, one answered on `bash:read` only
    # the reads.
    coarse_key = f"{POLICY_ACTION_TYPE}:{tool}"
    fine_key = f"{coarse_key}:{cls}"
    store = _get_store()
    for key in (coarse_key, fine_key):
        rule = store.get_permission(key)
        if rule is None:
            continue
        if rule.decision == DECISION_ALWAYS_APPROVE and not secret:
            return {"decision": "allow", "class": cls}
        if rule.decision == DECISION_ALWAYS_DENY:
            return {
                "decision": "deny",
                "class": cls,
                "reason": f"a remembered rule denies {key}",
            }

    reason = (
        "the input names a secret path, which asks in every context"
        if secret
        else f"{cls} is above the {context} bar"
    )
    action = store.queue_action(
        action_type=POLICY_ACTION_TYPE,
        description=f"{agent or 'an external agent'} asks to run {tool}",
        payload={
            "agent": agent,
            "tool": tool,
            "arguments": tool_input,
            "class": cls,
            "context": context,
            **({"secret": True} if secret else {}),
            **({"principal": caller} if caller else {}),
            **_terminal_of(body),
        },
        permission_key=fine_key,
        tier=tier_for(cls),
        ttl_hours=1,
    )
    logger.info("policy/decide parked %s (%s) for %r as %s",
                tool, cls, agent or "an external agent", action.id)
    return {
        "decision": "ask",
        "class": cls,
        "reason": reason,
        "approval": {
            "action_id": action.id,
            "poll": f"/v1/approvals/{action.id}",
        },
    }


# ---------------------------------------------------------------------------
# GET /v1/policy, POST /v1/policy/rules, POST /v1/policy/bar — the owner's side
# ---------------------------------------------------------------------------

#: What a bar may be set to. ``install`` is not one: it always asks.
BARS = (NONE, READ, WRITE, NETWORK, DESTRUCTIVE)

_RULE_DECISIONS = {"allow": DECISION_ALWAYS_APPROVE, "deny": DECISION_ALWAYS_DENY}


def _config_path() -> Path:
    """The file ``load_config`` read, resolved the way it resolves it."""
    named = os.environ.get("OPENJARVIS_CONFIG")
    return Path(named).expanduser().resolve() if named else get_config_path()


def _rewrite_bar(path: Path, context: str, bar: str) -> None:
    """Replace one ``<context> = "..."`` line inside ``[security.approval_policy]``.

    Line-level, so every comment in a hand-authored config survives. A
    section with no such line gains one after its last setting, so a context
    added after the config was written (``sandboxed``) can still be set here;
    a file with no such section raises rather than growing one somewhere it
    may not belong.
    """
    text = path.read_text(encoding="utf-8")
    section = re.search(
        r"^\[security\.approval_policy\][ \t]*\n(.*?)(?=^\[|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if section is None:
        raise ValueError(f"{path} has no [security.approval_policy] section")
    body, count = re.subn(
        rf'^{context}[ \t]*=[ \t]*"[^"\n]*"',
        f'{context} = "{bar}"',
        section.group(1),
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        lines = body.splitlines(keepends=True)
        # After the last setting, not at the very end: trailing comments and
        # blank lines belong to whatever table follows.
        last = max(
            (i for i, line in enumerate(lines)
             if line.strip() and not line.lstrip().startswith("#")),
            default=-1,
        )
        if last >= 0 and not lines[last].endswith("\n"):
            lines[last] += "\n"
        lines.insert(last + 1, f'{context} = "{bar}"\n')
        body = "".join(lines)
    tmp = path.with_name(path.name + ".tmp")
    rewritten = text[: section.start(1)] + body + text[section.end(1) :]
    tmp.write_text(rewritten, encoding="utf-8")
    tmp.replace(path)


@router.get("/v1/policy")
async def read_policy(request: Request) -> Dict[str, Any]:
    """The bars an outside agent is judged against, and every remembered rule."""
    _require_enabled(request)
    policy = getattr(request.app.state.config.security, "approval_policy", None)
    prefix = f"{POLICY_ACTION_TYPE}:"
    rules = [
        rule.to_dict()
        for rule in _get_store().list_permissions()
        if rule.permission_key.startswith(prefix)
    ]
    return {
        "enabled": bool(getattr(policy, "enabled", False)),
        "context": AUTONOMOUS,
        "bars": {context: threshold(policy, context) for context in CONTEXTS},
        "choices": list(BARS),
        "classes": list(CLASSES),
        "rules": rules,
    }


@router.post("/v1/policy/rules")
async def write_policy_rule(
    request: Request, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """``{"tool", "class"?, "decision": "allow"|"deny"|"clear"}`` — one rule.

    No class = the coarse rule for every class of that tool, checked first.
    """
    _require_enabled(request)
    caller = _require_writer(request)
    body = body or {}
    tool = str(body.get("tool") or "").strip()
    if not tool or ":" in tool:
        raise HTTPException(status_code=422, detail="`tool` is required and has no ':'")
    cls = body.get("class") or None
    if cls is not None and cls not in CLASSES:
        raise HTTPException(
            status_code=422, detail=f"`class` must be one of {', '.join(CLASSES)}"
        )
    decision = body.get("decision")
    if decision not in (*_RULE_DECISIONS, "clear"):
        raise HTTPException(
            status_code=422, detail="`decision` must be allow, deny or clear"
        )
    key = f"{POLICY_ACTION_TYPE}:{tool}" + (f":{cls}" if cls else "")
    store = _get_store()
    if decision == "clear":
        store.clear_permission(key)
    else:
        store.set_permission(
            key,
            _RULE_DECISIONS[decision],
            approved=decision == "allow",
            notes=f"set by {caller}",
        )
    logger.info("policy rule %s -> %s by %s", key, decision, caller)
    return {"key": key, "decision": decision}


@router.post("/v1/policy/bar")
async def write_policy_bar(
    request: Request, body: Optional[Dict[str, Any]] = Body(default=None)
) -> Dict[str, Any]:
    """``{"context"?, "bar"}`` — live at once, and written to the config file.

    The file is written first: a bar that could not be persisted is refused
    rather than left running until the next restart silently undoes it.
    """
    _require_enabled(request)
    caller = _require_writer(request)
    body = body or {}
    context = str(body.get("context") or AUTONOMOUS)
    if context not in CONTEXTS:
        raise HTTPException(
            status_code=422, detail=f"`context` must be one of {', '.join(CONTEXTS)}"
        )
    bar = body.get("bar")
    if bar not in BARS:
        raise HTTPException(
            status_code=422, detail=f"`bar` must be one of {', '.join(BARS)}"
        )
    policy = getattr(request.app.state.config.security, "approval_policy", None)
    if policy is None:
        raise HTTPException(
            status_code=409, detail="no [security.approval_policy] loaded"
        )
    path = _config_path()
    try:
        _rewrite_bar(path, context, bar)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    setattr(policy, context, bar)
    logger.info("policy bar %s -> %s by %s", context, bar, caller)
    return {"context": context, "bar": bar}


__all__ = [
    "BARS",
    "POLICY_ACTION_TYPE",
    "RELAY_ACTION_TYPE",
    "classify_proposal",
    "router",
]
