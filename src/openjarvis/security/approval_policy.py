"""Approval policy — what the gate asks for, by command class and context.

Enabled by ``security.approval_policy.enabled`` on top of
``security.enforce_tool_confirmation``; off, patch #2's gate parks every
gated call unchanged. On:

- every ``shell_exec`` command is classified read / write / network /
  install / destructive by :func:`classify_command` — a pure function;
  unrecognised is write; across a pipe or an ``&&`` / ``;`` chain the
  highest class wins;
- the execution context (interactive / autonomous / headless) names the
  highest class approved without asking; ``install`` always asks, whatever
  the bar, and a remembered "always allow" does not cover it either;
- a typed yes / always / no on the channel a request came from answers it.

One broker: every decision is a row in the ApprovalStore. There is no
MCP-side auto-approve in this tree — an MCP ``destructiveHint`` only sets
``requires_confirmation`` and lands in the same gate — and
``jarvis agents ask --yes`` merely selects this gate over a TTY prompt.
"""

from __future__ import annotations

import ast
import re
import shlex
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

READ = "read"
WRITE = "write"
NETWORK = "network"
INSTALL = "install"
DESTRUCTIVE = "destructive"
CLASSES = (READ, WRITE, NETWORK, INSTALL, DESTRUCTIVE)

# ``none`` is a threshold only: nothing is approved without asking.
NONE = "none"
_RANK = {NONE: -1, **{cls: i for i, cls in enumerate(CLASSES)}}

INTERACTIVE = "interactive"
AUTONOMOUS = "autonomous"
HEADLESS = "headless"
CONTEXTS = (INTERACTIVE, AUTONOMOUS, HEADLESS)

SHELL_TOOLS = frozenset({"shell_exec", "docker_shell_exec"})
TOOL_CLASSES: Dict[str, str] = {
    "channel_send": NETWORK,
    "file_delete": DESTRUCTIVE,
}

_READ_CMDS = frozenset(
    """ls cat head tail less more grep egrep fgrep rg ag fd pwd echo printf wc
    sort uniq cut awk tr diff cmp stat file du df ps top htop uptime whoami id
    uname hostname date which whereis type printenv tree basename dirname
    realpath readlink md5sum sha1sum sha256sum jq yq column true false test [
    sleep man help xxd od strings nproc free lsblk lscpu lsof history bat exa
    eza lsusb lspci getconf locale""".split()
)
_WRITE_CMDS = frozenset(
    """mkdir touch cp mv ln chmod chown chgrp tee tar unzip zip gzip gunzip
    bzip2 xz patch install rename""".split()
)
_NETWORK_CMDS = frozenset(
    """curl wget ssh scp sftp rsync nc ncat netcat telnet ping ping6 dig
    nslookup host traceroute tracepath ftp aria2c http https gh mosh""".split()
)
_DESTRUCTIVE_CMDS = frozenset(
    """rm rmdir shred dd mkfs fdisk parted wipefs truncate kill killall pkill
    reboot shutdown halt poweroff""".split()
)
# Package managers: install-shaped verbs ask always; remove-shaped destroy.
_PKG_INSTALL = frozenset("install i add ci get tool -S -Sy -Syu upgrade update".split())
_PKG_REMOVE = frozenset("uninstall remove rm purge autoremove -R -Rs prune".split())
_PKG_MANAGERS = frozenset(
    """pip pip3 pipx uv npm yarn pnpm bun cargo go gem brew apt apt-get dnf yum
    pacman zypper apk snap flatpak conda mamba poetry""".split()
)
_WRAPPERS = frozenset("sudo doas env nohup time command exec nice busybox".split())
_SHELLS = frozenset("sh bash zsh dash fish ksh".split())
_GIT_READ = frozenset(
    """status log diff show blame describe rev-parse ls-files grep shortlog
    reflog cat-file rev-list""".split()
)
_GIT_NETWORK = frozenset("push pull fetch clone remote ls-remote submodule".split())
_GIT_DESTRUCTIVE_FLAGS = frozenset("--hard -D -f --force --force-with-lease".split())

_SEGMENT_RE = re.compile(r"(?<!\\)(?:\|\||&&|[|;\n]|(?<![\\>])&(?!>))")
_SUBSHELL_RE = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
_REDIRECT_RE = re.compile(r"^\d*>>?|^&>")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def rank(cls: str) -> int:
    """Order of *cls*; an unknown name ranks as write (the unrecognised class)."""
    return _RANK.get(cls, _RANK[WRITE])


def classify_command(command: str) -> str:
    """Class of a shell command line; the highest segment wins."""
    best = -1
    for segment in _SEGMENT_RE.split(command or ""):
        if segment.strip():
            best = max(best, rank(_classify_segment(segment)))
    return CLASSES[best] if best >= 0 else WRITE


def _classify_segment(segment: str) -> str:
    best = -1
    for inner in _SUBSHELL_RE.findall(segment):
        best = max(best, rank(classify_command(inner[0] or inner[1])))
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return WRITE
    redirected = False
    words = []
    target_next = False
    for tok in tokens:
        match = _REDIRECT_RE.match(tok)
        if match or target_next:
            target = tok[match.end() :] if match else tok
            target_next = match is not None and not target
            # A dup (``2>&1``) or /dev/null writes nothing.
            if target and not target.startswith("&") and target != "/dev/null":
                redirected = True
            continue
        if words or not _ASSIGN_RE.match(tok):
            words.append(tok)
    cls = _classify_words(words) if words else (WRITE if redirected else READ)
    if redirected:
        cls = CLASSES[max(rank(cls), rank(WRITE))]
    return CLASSES[max(rank(cls), best)]


def _classify_words(words: list[str]) -> str:
    name = words[0].rsplit("/", 1)[-1]
    rest = words[1:]
    if name in _WRAPPERS:
        return _classify_words(rest) if rest else READ
    if name == "timeout" and len(rest) > 1:
        return _classify_words(rest[1:])
    if name == "xargs":
        inner = [w for w in rest if not w.startswith("-")]
        return _classify_words(inner) if inner else WRITE
    if name in _SHELLS:
        for flag, arg in zip(rest, rest[1:]):
            if flag == "-c":
                return classify_command(arg)
        return WRITE
    if name == "python" or name == "python3":
        if rest[:2] == ["-m", "pip"]:
            return _classify_pkg("pip", rest[2:])
        return WRITE
    if name == "git":
        return _classify_git(rest)
    if name == "find":
        if "-delete" in rest or any(
            a == "-exec" and b in _DESTRUCTIVE_CMDS for a, b in zip(rest, rest[1:])
        ):
            return DESTRUCTIVE
        return READ
    if name == "sed":
        return WRITE if any(a == "-i" or a.startswith("-i") for a in rest) else READ
    if name == "docker":
        verb = rest[0] if rest else ""
        if verb in {"rm", "rmi", "prune", "system", "volume"}:
            return DESTRUCTIVE
        if verb in {"pull", "push", "login"}:
            return NETWORK
        if verb in {"ps", "images", "logs", "inspect", "version", "info"}:
            return READ
        return WRITE
    if name == "kubectl":
        return DESTRUCTIVE if rest[:1] == ["delete"] else WRITE
    if name == "npx":
        return INSTALL
    if name in _PKG_MANAGERS:
        return _classify_pkg(name, rest)
    if name in _DESTRUCTIVE_CMDS or name.startswith("mkfs"):
        return DESTRUCTIVE
    if name in _NETWORK_CMDS:
        return NETWORK
    if name in _READ_CMDS:
        return READ
    if name in _WRITE_CMDS:
        return WRITE
    return WRITE


def _classify_pkg(manager: str, rest: list[str]) -> str:
    known = _PKG_INSTALL | _PKG_REMOVE
    verbs = [w for w in rest if not w.startswith("-") or w in known]
    if manager == "uv" and verbs[:1] == ["pip"]:
        verbs = verbs[1:]
    verb = verbs[0] if verbs else ""
    if verb in _PKG_REMOVE:
        return DESTRUCTIVE
    if verb in _PKG_INSTALL or (manager == "go" and verb == "get"):
        return INSTALL
    return READ if verb in {"list", "show", "search", "info", "freeze"} else WRITE


def _classify_git(rest: list[str]) -> str:
    verb = next((w for w in rest if not w.startswith("-")), "")
    if verb == "rm" or verb == "clean":
        return DESTRUCTIVE
    if verb in {"reset", "branch", "push", "stash"}:
        if verb == "stash" and any(w in {"drop", "clear"} for w in rest):
            return DESTRUCTIVE
        if any(w in _GIT_DESTRUCTIVE_FLAGS for w in rest):
            return DESTRUCTIVE
    if verb in {"checkout", "restore"} and (verb == "restore" or "--" in rest):
        return DESTRUCTIVE
    if verb in _GIT_NETWORK:
        return NETWORK
    if verb in _GIT_READ or not verb:
        return READ
    if rest == ["branch"]:
        return READ
    return WRITE


def classify_tool_call(tool: str, arguments: Any) -> str:
    """Class of a gated tool call; a shell tool is judged by its command."""
    if tool not in SHELL_TOOLS:
        return TOOL_CLASSES.get(tool, WRITE)
    params = arguments
    if isinstance(params, str):
        try:
            params = ast.literal_eval(params)
        except (ValueError, SyntaxError):
            return WRITE
    command = params.get("command") if isinstance(params, dict) else None
    return classify_command(command) if isinstance(command, str) else WRITE


def is_policy_on(security: Any) -> bool:
    """True only when both the gate and the policy are really enabled."""
    if getattr(security, "enforce_tool_confirmation", False) is not True:
        return False
    return getattr(getattr(security, "approval_policy", None), "enabled", False) is True


def threshold(policy: Any, context: str) -> str:
    """Highest class *context* approves unasked; anything unknown is ``none``."""
    value = getattr(policy, context, NONE) if context in CONTEXTS else NONE
    return value if value in _RANK else NONE


def auto_approved(policy: Any, context: str, cls: str) -> bool:
    """Whether *cls* runs unasked in *context*. Install never does."""
    if cls == INSTALL:
        return False
    return rank(cls) <= _RANK[threshold(policy, context)]


# -- Channel answers --------------------------------------------------------

_origin = threading.local()

APPROVE = "approve"
ALWAYS = "always"
DENY = "deny"
_ANSWERS = {
    **dict.fromkeys(("yes", "y", "approve", "approved", "ok", "allow"), APPROVE),
    **dict.fromkeys(("always", "always allow", "yes always"), ALWAYS),
    **dict.fromkeys(("no", "n", "deny", "denied", "reject", "cancel"), DENY),
}


@contextmanager
def channel_origin(channel: str, sender: str, conversation: str = "") -> Iterator[None]:
    """Mark the lane on this thread as opened by *sender* on *channel*.

    The gate copies it into the parked request so an answer can find it.
    """
    _origin.value = {
        "origin_channel": channel,
        "origin_sender": sender,
        "origin_conversation": conversation or sender,
    }
    try:
        yield
    finally:
        _origin.value = None


def current_origin() -> Optional[Dict[str, str]]:
    return getattr(_origin, "value", None)


def parse_answer(text: str) -> Optional[str]:
    return _ANSWERS.get(" ".join((text or "").lower().replace(".", "").split()))


def approval_card(action: Any) -> str:
    payload = getattr(action, "payload", None) or {}
    tool = payload.get("tool", "?")
    cls = payload.get("class")
    args = str(payload.get("arguments", ""))[:200]
    head = f"Approval needed: {tool} [{cls}]" if cls else f"Approval needed: {tool}"
    return f"{head} {args}\nReply yes (once), always, or no."


def answer_from_channel(
    store: Any, *, channel: str, sender: str, text: str, trust: str = ""
) -> Optional[str]:
    """Route a typed yes/always/no to the oldest request parked from *channel*.

    Returns the reply to send, or ``None`` when *text* is not an answer, no
    request is waiting, or *sender* may not answer: with ``channel.identity``
    on only the owner and trusted tiers decide, and never a stranger — a
    stranger's request is answered by the owner, not by the stranger; with
    identity off only the sender who opened the lane can.
    """
    decision = parse_answer(text)
    if decision is None or trust == "unknown":
        return None
    for action in store.list_pending():
        payload = action.payload or {}
        if payload.get("origin_channel") != channel:
            continue
        if not trust and payload.get("origin_sender") != sender:
            continue
        from openjarvis.tools.approval_store import (
            DECISION_ALWAYS_APPROVE,
            STATUS_APPROVED,
            STATUS_DENIED,
        )

        tool = payload.get("tool", "?")
        if decision == DENY:
            store.update_status(action.id, STATUS_DENIED)
            return f"Denied {tool}."
        if decision == ALWAYS:
            store.set_permission(
                action.permission_key, DECISION_ALWAYS_APPROVE, approved=True
            )
        store.update_status(action.id, STATUS_APPROVED)
        if decision == ALWAYS:
            return f"Always allowing {tool}."
        return f"Approved {tool}."
    return None


__all__ = [
    "ALWAYS",
    "APPROVE",
    "AUTONOMOUS",
    "CLASSES",
    "CONTEXTS",
    "DENY",
    "DESTRUCTIVE",
    "HEADLESS",
    "INSTALL",
    "INTERACTIVE",
    "NETWORK",
    "NONE",
    "READ",
    "SHELL_TOOLS",
    "TOOL_CLASSES",
    "WRITE",
    "answer_from_channel",
    "approval_card",
    "auto_approved",
    "channel_origin",
    "classify_command",
    "classify_tool_call",
    "current_origin",
    "is_policy_on",
    "parse_answer",
    "rank",
    "threshold",
]
