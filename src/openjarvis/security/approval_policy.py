"""Approval policy — what the gate asks for, by command class and context.

Enabled by ``security.approval_policy.enabled`` on top of
``security.enforce_tool_confirmation``; off, patch #2's gate parks every
gated call unchanged. On:

- every ``shell_exec`` command is classified read / write / network /
  install / destructive by :func:`classify_command` — a pure function;
  unrecognised is write; across a pipe or an ``&&`` / ``;`` chain the
  highest class wins;
- the execution context (interactive / autonomous / headless / sandboxed) names the
  highest class approved without asking; ``install`` always asks, whatever
  the bar, and a remembered "always allow" does not cover it either; so does
  every tool in :data:`ALWAYS_ASK`, whatever its class;
- a call whose input names a path under a secret root (``~/.config/pronis`` and
  ``security.secret_paths``) asks in every context, ``sandboxed`` included, and
  no remembered "always allow" answers it either (:func:`names_secret`);
- a typed yes / always / no on the channel a request came from answers it.

One broker: every decision is a row in the ApprovalStore. There is no
MCP-side auto-approve in this tree — an MCP ``destructiveHint`` only sets
``requires_confirmation`` and lands in the same gate — and
``jarvis agents ask --yes`` merely selects this gate over a TTY prompt.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import threading
from contextlib import contextmanager
from typing import Any, Dict, FrozenSet, Iterable, Iterator, Optional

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
#: A call the caller has already confined (a sandbox with one writable tree). Its
#: bar also governs ``install``, which asks in every other context: inside the
#: sandbox an install reaches nothing but the sandbox.
SANDBOXED = "sandboxed"
CONTEXTS = (INTERACTIVE, AUTONOMOUS, HEADLESS, SANDBOXED)

SHELL_TOOLS = frozenset({"shell_exec", "docker_shell_exec"})
TOOL_CLASSES: Dict[str, str] = {
    "channel_send": NETWORK,
    "file_delete": DESTRUCTIVE,
}

#: Tools that park for the owner on every call, in every context: neither a bar
#: nor a remembered "always allow" answers them, and with confirmation off they
#: are denied. A constant, not a setting: loosening it is a code change.
ALWAYS_ASK: FrozenSet[str] = frozenset(
    {
        "research_private", "vault_read", "code", "imap_draft",
        # A click or a keystroke can submit a form on a live site.
        "browser_click", "browser_type",
        # Restarts a service other people's sessions run through.
        "myst_restart",
    }
)

#: Always secret roots: the box's config folder, under its name and its older one
#: (a link to it once moved, the folder itself before). It holds the owner's cockpit
#: token, and whoever holds that approves their own cards. ``security.secret_paths``
#: adds to them.
SECRET_ROOTS = ("~/.config/pronis", "~/.config/hai")
#: Where every box keeps its keys and logins, whoever the owner is: a call naming
#: one asks like one naming the cockpit token. An owner's
#: own place, a private vault, still goes in ``security.secret_paths``.
CREDENTIAL_ROOTS = (
    "~/.ssh", "~/.gnupg", "~/.password-store", "~/.local/share/keyrings",
    "~/.netrc", "~/.git-credentials", "~/.config/gh", "~/.docker/config.json",
    "~/.aws", "~/.azure", "~/.config/gcloud", "~/.kube",
    "~/.mozilla", "~/.config/google-chrome", "~/.config/chromium",
)
_configured_secret_paths: tuple[str, ...] = ()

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
# ``create`` makes a conda environment from downloaded packages (and runs an
# ``npm create`` package).
_PKG_INSTALL = frozenset(
    "install i add ci get tool create -S -Sy -Syu upgrade update".split()
)
_PKG_REMOVE = frozenset("uninstall remove rm purge autoremove -R -Rs prune".split())
_PKG_MANAGERS = frozenset(
    """pip pip3 pipx uv npm yarn pnpm bun cargo go gem brew apt apt-get dnf yum
    pacman zypper apk snap flatpak conda mamba micromamba poetry""".split()
)
_WRAPPERS = frozenset(
    """sudo doas env nohup time command exec nice ionice busybox setsid
    stdbuf unbuffer""".split()
)
_SHELLS = frozenset("sh bash zsh dash fish ksh".split())
_GIT_READ = frozenset(
    """status log diff show blame describe rev-parse ls-files grep shortlog
    reflog cat-file rev-list""".split()
)
_GIT_NETWORK = frozenset("push pull fetch clone remote ls-remote submodule".split())
_GIT_DESTRUCTIVE_FLAGS = frozenset("--hard -D -f --force --force-with-lease".split())

# Options a wrapper takes a separate value for. Skipping the option but not its
# value leaves the value standing where the command should be, which is how
# ``sudo -u root rm -rf /tmp/x`` came to be classified by the word ``root`` and
# so to read as an unrecognised write.
_WRAPPER_VALUE_FLAGS: Dict[str, FrozenSet[str]] = {
    "sudo": frozenset({"-u", "-g", "-p", "-C", "-h", "-D", "-R", "--user", "--group"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "xargs": frozenset({"-I", "-i", "-n", "-P", "-d", "-E", "-s", "-a", "-L"}),
    # `git -C <path> status` reads its path as the verb without this.
    "git": frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"}),
}

#: kubectl verbs that only observe. Everything unlisted stays a write.
_KUBECTL_READ = frozenset(
    """get describe logs explain top version api-resources api-versions
    cluster-info diff auth events wait config""".split()
)

_SEP_RE = re.compile(r"\|\||&&|[|;\n]|(?<![>])&(?!>)")
_SUBSHELL_RE = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
_REDIRECT_RE = re.compile(r"^\d*>>?|^&>")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def rank(cls: str) -> int:
    """Order of *cls*; an unknown name ranks as write (the unrecognised class)."""
    return _RANK.get(cls, _RANK[WRITE])


def _split_segments(command: str) -> list[str]:
    """Split a line on shell separators that are not inside quotes.

    A separator inside quotes belongs to an argument, not to the line: in
    ``bash -c 'cd /tmp; rm -rf *'`` the ``;`` is part of the script, and a
    quote-blind split cuts it into two fragments that each fail to parse and
    fall to the unrecognised default — which classified the whole line as a
    write. Splitting outside quotes only keeps the script as one word, so the
    ``-c`` handler below sees it and classifies what it actually runs.
    """
    segments: list[str] = []
    buffer: list[str] = []
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            buffer.append(char)
            if char == "\\" and quote == '"' and index + 1 < len(command):
                index += 1
                buffer.append(command[index])
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
            buffer.append(char)
        elif char == "\\" and index + 1 < len(command):
            buffer.append(char)
            index += 1
            buffer.append(command[index])
        else:
            separator = _SEP_RE.match(command, index)
            if separator:
                segments.append("".join(buffer))
                buffer = []
                index = separator.end()
                continue
            buffer.append(char)
        index += 1
    segments.append("".join(buffer))
    return segments


# A container started with any of these holds the host, not a sandbox: root on
# its files, its processes or its network.
_CONTAINER_START = frozenset({"run", "create", "exec"})
_CONTAINER_ESCAPE_FLAGS = frozenset(
    {"--privileged", "--cap-add", "--security-opt", "--device"}
)
_HOST_NAMESPACES = frozenset(
    {"pid", "network", "net", "ipc", "uts", "userns", "cgroupns"}
)
_HOST_DIRS = (
    "/etc", "/root", "/proc", "/sys", "/dev", "/boot", "/run", "/var/run",
    "/usr", "/bin", "/sbin", "/lib", "/var/lib",
)


def _host_path(source: str) -> bool:
    """A bind source that exposes the host: its root, a system dir, a home's
    root or a dotfile in it, or a container engine's socket."""
    path = source.rstrip("/") or "/"
    if path in ("/", "~", "$HOME", "${HOME}", "/home") or ".sock" in path:
        return True
    if any(seg.startswith(".") and seg not in (".", "..") for seg in path.split("/")):
        return True  # ~/.ssh, $HOME/.config, /home/x/.gnupg, .env
    if path.startswith("/home/") and path.count("/") == 2:
        return True  # a whole home directory
    return any(path == d or path.startswith(d + "/") for d in _HOST_DIRS)


def _hands_over_the_host(args: list[str]) -> bool:
    """True when a docker/podman run gives the container the host.

    Over-reads on purpose: a flag after the image is the container's own
    argument, yet still counts; a wrong "destructive" only asks the owner.
    """
    for index, word in enumerate(args):
        flag, eq, value = word.partition("=")
        if not eq and index + 1 < len(args):
            value = args[index + 1]
        if flag.startswith("-v") and len(flag) > 2 and not flag.startswith("--"):
            flag, value = "-v", word[2:]
        if flag in _CONTAINER_ESCAPE_FLAGS:
            return True
        if flag[2:] in _HOST_NAMESPACES and flag.startswith("--") and value == "host":
            return True
        if flag in ("-v", "--volume"):
            source = value.split(":", 1)[0]
        elif flag == "--mount":
            fields = dict(part.partition("=")[::2] for part in value.split(","))
            source = fields.get("source") or fields.get("src", "")
        else:
            continue
        if source and _host_path(source):
            return True
    return False


def classify_command(command: str) -> str:
    """Class of a shell command line; the highest segment wins."""
    best = -1
    for segment in _split_segments(command or ""):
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


def _strip_wrapper_options(name: str, rest: list[str]) -> list[str]:
    """Drop a wrapper's own options and environment assignments.

    What remains starts at the wrapped command, so the classification is of
    what actually runs rather than of whichever word happened to follow the
    wrapper's name.
    """
    takes_value = _WRAPPER_VALUE_FLAGS.get(name, frozenset())
    index = 0
    while index < len(rest):
        word = rest[index]
        if word == "--":
            index += 1
            break
        if word.startswith("-") and word != "-":
            index += 1
            if word in takes_value and index < len(rest):
                index += 1
            continue
        if _ASSIGN_RE.match(word):
            index += 1
            continue
        break
    return rest[index:]


def _classify_words(words: list[str]) -> str:
    name = words[0].rsplit("/", 1)[-1]
    rest = words[1:]
    if name in _WRAPPERS or name in ("timeout", "xargs"):
        inner = _strip_wrapper_options(name, rest)
        if name == "timeout":
            inner = inner[1:]  # the duration, which is not the command
        if not inner:
            return READ if name in _WRAPPERS else WRITE
        # An option left standing means the table above does not know this
        # wrapper's flags; the wrapped command is then unread, and unread is
        # the unrecognised class, never read.
        return WRITE if inner[0].startswith("-") else _classify_words(inner)
    if name in _SHELLS:
        for index, word in enumerate(rest[:-1]):
            # ``-ec`` bundles the script flag with others, and a here-string
            # feeds one the same way; both were read as an unrecognised write.
            bundled = (
                word.startswith("-")
                and not word.startswith("--")
                and "c" in word[1:]
            )
            if bundled or word in ("-c", "--command", "<<<"):
                return classify_command(rest[index + 1])
        return WRITE
    if name == "eval":
        return classify_command(" ".join(rest)) if rest else READ
    if name == "python" or name == "python3":
        if rest[:2] == ["-m", "pip"]:
            return _classify_pkg("pip", rest[2:])
        return WRITE
    if name == "git":
        return _classify_git(rest)
    if name == "find":
        if "-delete" in rest:
            return DESTRUCTIVE
        # Looking one word past ``-exec`` sees ``sh`` and stops; the command it
        # is about to run is the rest of the clause, up to ``;`` or ``+``.
        best = rank(READ)
        for index, word in enumerate(rest):
            if word not in ("-exec", "-execdir", "-ok", "-okdir"):
                continue
            clause = []
            for token in rest[index + 1 :]:
                if token in (";", "\\;", "+"):
                    break
                clause.append(token)
            if clause:
                best = max(best, rank(_classify_words(clause)))
        return CLASSES[best]
    if name == "sed":
        for arg in rest:
            if arg.startswith("--in-place"):
                return WRITE
            if arg.startswith("-") and not arg.startswith("--") and "i" in arg[1:]:
                return WRITE
        return READ
    if name in ("docker", "podman"):
        verb = rest[0] if rest else ""
        sub_verb = rest[1] if len(rest) > 1 else ""
        starts = verb in _CONTAINER_START or (
            verb == "container" and sub_verb in _CONTAINER_START
        )
        if starts and _hands_over_the_host(rest):
            return DESTRUCTIVE
        # ``system`` and ``volume`` are groups, not deletions: ``system df`` and
        # ``volume ls`` only read. It is the prune/rm members that destroy.
        if verb in {"rm", "rmi", "prune"} or sub_verb in {"prune", "rm"}:
            return DESTRUCTIVE
        if verb in {"system", "volume", "image", "container", "network"}:
            return READ if sub_verb in {"df", "ls", "inspect"} else WRITE
        if verb in {"pull", "push", "login"}:
            return NETWORK
        if verb in {"ps", "images", "logs", "inspect", "version", "info"}:
            return READ
        return WRITE
    if name == "kubectl":
        verb = next((w for w in rest if not w.startswith("-")), "")
        if verb == "delete":
            return DESTRUCTIVE
        if verb in _KUBECTL_READ:
            return READ
        if verb == "exec" and "--" in rest:
            return _classify_words(rest[rest.index("--") + 1 :]) or WRITE
        return WRITE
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
    rest = _strip_wrapper_options("git", rest)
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


def configure_secret_paths(security: Any) -> None:
    """Read ``security.secret_paths``; called once per process from ``load_config``.

    ``None`` (or anything without a real list) clears it, the upstream state.
    """
    global _configured_secret_paths
    paths = getattr(security, "secret_paths", None)
    _configured_secret_paths = (
        tuple(p for p in paths if isinstance(p, str) and p.strip())
        if isinstance(paths, (list, tuple))
        else ()
    )


def secret_roots() -> tuple[str, ...]:
    return (*SECRET_ROOTS, *CREDENTIAL_ROOTS, *_configured_secret_paths)


def _expand(path: str) -> str:
    home = os.path.expanduser("~")
    for var in ("${HOME}", "$HOME"):
        path = path.replace(var, home)
    return os.path.normpath(os.path.expanduser(path))


# A word is also read as the pieces a shell would split it into around a
# redirect, an ``=``, a quote, a subshell or a list separator.
_PATH_BREAKS = re.compile(r"[<>|;&()`'\",{}\[\]=:]+")


def _words(text: str) -> Iterator[str]:
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    for word in words:
        yield word
        yield from (part for part in _PATH_BREAKS.split(word) if part)


def names_secret(arguments: Any, roots: Optional[Iterable[str]] = None) -> bool:
    """True when any string in *arguments* names a path under a secret root.

    Pure: it never touches the filesystem, so a path is matched by its spelling
    (``~``, ``$HOME`` and ``..`` resolved) and a glob or a relative path from a
    changed directory is not seen. *roots* defaults to :func:`secret_roots`.
    """
    resolved = [_expand(r) for r in (secret_roots() if roots is None else roots) if r]
    if not resolved:
        return False

    def under(word: str) -> bool:
        path = _expand(word)
        return any(path == r or path.startswith(r.rstrip("/") + "/") for r in resolved)

    def walk(value: Any) -> bool:
        if isinstance(value, dict):
            return any(walk(v) for v in value.values())
        if isinstance(value, (list, tuple)):
            return any(walk(v) for v in value)
        if not isinstance(value, str):
            return False
        # The gate hands arguments over as the repr of a dict.
        if value.lstrip()[:1] in ("{", "["):
            try:
                parsed = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                parsed = None
            if isinstance(parsed, (dict, list, tuple)):
                return walk(parsed)
        return any(under(word) for word in _words(value))

    return walk(arguments)


def always_asks(tool: str, cls: Optional[str]) -> bool:
    """True when neither a bar nor a remembered rule may answer this call."""
    return cls == INSTALL or tool in ALWAYS_ASK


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
    """Whether *cls* runs unasked in *context*. Install never does, except sandboxed."""
    if cls == INSTALL and context != SANDBOXED:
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
        if getattr(action, "model_consent", False) is True:
            continue  # only the named Approvals principal can answer this card
        payload = action.payload or {}
        if payload.get("origin_channel") != channel:
            continue
        # Someone else's request is the owner's to decide, never a typed answer (D.131).
        if payload.get("private"):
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
        # A secret-path call is answered once: its rule would allow every
        # other call of its kind, and never this one.
        if decision == ALWAYS and payload.get("secret"):
            decision = APPROVE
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
    "ALWAYS_ASK",
    "APPROVE",
    "AUTONOMOUS",
    "CLASSES",
    "CONTEXTS",
    "DENY",
    "DESTRUCTIVE",
    "HEADLESS",
    "SANDBOXED",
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
    "always_asks",
    "auto_approved",
    "channel_origin",
    "classify_command",
    "classify_tool_call",
    "configure_secret_paths",
    "current_origin",
    "is_policy_on",
    "names_secret",
    "parse_answer",
    "rank",
    "secret_roots",
    "threshold",
]
