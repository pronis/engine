"""Taint tracking — information flow control.

Prevents data leakage through tool chains.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


class TaintLabel(str, Enum):
    """Labels for tainted data."""

    PII = "pii"
    SECRET = "secret"
    USER_PRIVATE = "user_private"
    EXTERNAL = "external"
    CHAT = "chat"


@dataclass(frozen=True)
class TaintSet:
    """Immutable set of taint labels attached to data."""

    labels: FrozenSet[TaintLabel] = field(default_factory=frozenset)

    def union(self, other: TaintSet) -> TaintSet:
        """Merge two taint sets."""
        return TaintSet(labels=self.labels | other.labels)

    def has(self, label: TaintLabel) -> bool:
        """Check if a specific label is present."""
        return label in self.labels

    def __bool__(self) -> bool:
        return bool(self.labels)

    @classmethod
    def from_labels(cls, *labels: TaintLabel) -> TaintSet:
        """Create from one or more labels."""
        return cls(labels=frozenset(labels))


# Sink policy: which taint labels are forbidden for each tool
# If a tool appears here, data with any of the listed labels MUST NOT
# be passed to that tool.
#: Said by every tool whose query leaves the box (web_search, research). A bare
#: name matches no PII pattern, so a query naming a private person is never
#: carded; the model is told to search by role instead (owner, 2026-12-09).
QUERY_PRIVACY = (
    "Never put a private person's name, contact details or other identifying"
    " detail in the query (someone from the owner's chats, contacts or life):"
    " search by their role, organisation, place or topic instead. Public figures"
    " and companies may be named."
)

SINK_POLICY: Dict[str, Set[TaintLabel]] = {
    # CHAT (2026-11-29, owner): after a @jarvis turn reads the chat, outbound
    # tools are carded for the owner and refused for others. It is not EXTERNAL
    # because web results are EXTERNAL and a second web search must stay allowed.
    "web_search": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.CHAT},
    # research's `research` sends its question to the web, so it guards what
    # web_search guards (PII added 2026-12-09, after a run went around web_search).
    "research": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.CHAT},
    "code": {TaintLabel.CHAT},
    # http_request is the primary outbound-exfiltration sink (is_local=False):
    # tainted data must never be POSTed/GET-appended to an arbitrary URL.
    "http_request": {TaintLabel.PII, TaintLabel.SECRET},
    "channel_send": {TaintLabel.SECRET},
    "channel_tools": {TaintLabel.SECRET},
    "code_interpreter": {TaintLabel.SECRET},
    # File writes can stage data for later exfiltration; block secrets.
    "file_write": {TaintLabel.SECRET},
}

# CHAT also gates every tool that sends, stores or steers outward, not only the
# three above: writing a remembered "fact", staging a document, or a URL.
# The browser's read-only tools (extract, axtree, screenshot) stay open.
for _sink in (
    "http_request", "channel_send", "channel_tools", "code_interpreter",
    "file_write", "document_write", "remember", "shell_exec", "git_tool",
    "browser_navigate", "browser_click", "browser_type",
    # The calendar and Google documents are seen by other people, so a chat
    # message must not steer them unasked (owner, 2026-12-27).
    "calendar_add_event", "gdocs_append", "gdocs_replace", "gdrive_save", "gdrive_bin",
):
    SINK_POLICY.setdefault(_sink, set()).add(TaintLabel.CHAT)
# An address carries text out as a search query does.
SINK_POLICY["browser_navigate"].add(TaintLabel.SECRET)

# Tools whose output is the owner's private material whatever it says: notes,
# messages, mail, calendar, contacts and documents. It rides the turn as
# USER_PRIVATE, so a conversation holding it asks before it leaves the owner's
# computers (model_egress).
PRIVATE_OUTPUT_TOOLS: FrozenSet[str] = frozenset({
    "vault_find", "vault_read", "research_private", "knowledge_search",
    "chat_messages", "mail", "today",
    "gmail_search_emails", "gmail_get_thread", "gmail_list_unread",
    "calendar_get_events_today", "calendar_search_events", "calendar_next_meeting",
    "contacts_find", "contacts_get_info",
    "gdrive_search_files", "gdrive_get_document", "gdrive_list_recent",
})

# Sinks that EXTERNAL content (a channel message, a fetched document, a web,
# browser or MCP tool result) may only drive after an explicit approval.
# ``remember`` writes a line every later prompt recalls.
EXTERNAL_SINKS: FrozenSet[str] = frozenset(
    {"channel_send", "shell_exec", "file_write", "git_tool", "remember"}
)

# JSON-safe metadata keys written at ingest points.
TAINT_KEY = "taint"
INJECTION_KEY = "injection"

# Patterns for auto-detecting taint in text
_PII_PATTERNS = [
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),  # email
    re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),  # credit card
    re.compile(r"\b\+?1?\s*\(?[2-9]\d{2}\)?\s*[-.\s]?\d{3}\s*[-.\s]?\d{4}\b"),  # phone
]

_SECRET_PATTERNS = [
    re.compile(r"(?:sk|pk|api)[_-][a-zA-Z0-9]{20,}"),  # API keys
    re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,}"),  # GitHub tokens
    re.compile(r"-----BEGIN (?:RSA |EC |DSA )?PRIVATE KEY-----"),  # Private keys
    re.compile(
        r"(?:bearer|token|password|secret|key)\s*[=:]\s*\S{8,}",
        re.IGNORECASE,
    ),  # Generic secrets
]


# ``security.sensitive_terms_file`` and ``security.taint_generic_patterns``,
# read once by ``configure_detector`` at config load. The defaults are the
# upstream state: no configured list, generic patterns on.
_sensitive_path: str = ""
_people_path: str = ""
_generic_patterns: bool = True
# ``security.sink_policy_asks``. Upstream a SINK_POLICY hit is a hard refusal
# with no approval offered, which is the right answer for a lane with nobody to
# ask and the wrong one for a lane with an owner watching it. False keeps the
# refusal.
_sink_policy_asks: bool = False
# ``security.others_personal_data_asks``: a PII hit in a run for someone else
# goes to the owner's card instead of a refusal.
_others_pii_asks: bool = False
# ``security.web_unrestricted_askers``, and the only two tools it opens.
_web_unrestricted: FrozenSet[str] = frozenset()
WEB_QUERY_TOOLS: FrozenSet[str] = frozenset({"web_search", "research"})

_LABEL_PREFIXES = (("secret:", TaintLabel.SECRET), ("pii:", TaintLabel.PII))


def configure_detector(security: Any) -> None:
    """Point ``auto_detect_taint`` at the owner's own sensitive-terms list.

    Called once per process from ``load_config``. ``None`` (or anything not
    carrying the fields) restores the upstream state, which is what tests and
    library callers that never load a config get.
    """
    global _sensitive_path, _generic_patterns, _sink_policy_asks, _others_pii_asks
    global _people_path, _web_unrestricted
    _sensitive_path = str(getattr(security, "sensitive_terms_file", "") or "")
    _people_path = str(getattr(security, "people_file", "") or "")
    # Only a real ``True`` opens the ask, so a mock or a partial config cannot
    # turn a refusal into a prompt by accident.
    _sink_policy_asks = getattr(security, "sink_policy_asks", False) is True
    _others_pii_asks = getattr(security, "others_personal_data_asks", False) is True
    # Only a real list of names opens anything: a bare string would be read by letter.
    named = getattr(security, "web_unrestricted_askers", None)
    _web_unrestricted = frozenset(
        n.strip() for n in (named if isinstance(named, list) else ())
        if isinstance(n, str) and n.strip()
    )
    # Anything but a real ``False`` keeps the generic patterns, so a mock or a
    # partial config cannot silently switch detection off.
    _generic_patterns = getattr(security, "taint_generic_patterns", True) is not False


@lru_cache(maxsize=4)
def _compile_rules(path: str, stamp: float) -> Tuple[Tuple[Any, TaintLabel], ...]:
    """Parse the sensitive-terms file. Cached on (path, mtime), so an edit
    takes effect without a restart and a hot loop does not re-parse."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        return ()
    rules: List[Tuple[Any, TaintLabel]] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        label = TaintLabel.PII
        for prefix, prefixed in _LABEL_PREFIXES:
            if entry.lower().startswith(prefix):
                label, entry = prefixed, entry[len(prefix) :].strip()
                break
        if not entry:
            continue
        if len(entry) > 1 and entry.startswith("/") and entry.endswith("/"):
            try:
                pattern = re.compile(entry[1:-1], re.IGNORECASE)
            except re.error as exc:
                # A bad line is skipped, never fatal: this file is hand-edited
                # and a typo in it must not take the whole lane down.
                logger.warning("%s line %d is not a valid regex: %s", path, lineno, exc)
                continue
        else:
            pattern = re.compile(re.escape(entry), re.IGNORECASE)
        rules.append((pattern, label))
    return tuple(rules)


@lru_cache(maxsize=2)
def _compile_people(path: str, stamp: float) -> Optional[Any]:
    """One whole-word, case-insensitive pattern over every name in the file."""
    try:
        with open(path, encoding="utf-8") as fh:
            names = {
                n.strip() for n in fh.read().splitlines()
                if n.strip() and not n.lstrip().startswith("#")
            }
    except OSError:
        return None
    if not names:
        return None
    alternation = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)


def names_someone(text: str) -> bool:
    """Whether *text* (a sink call's arguments) names a person from ``people_file``."""
    if not _people_path:
        return False
    path = os.path.expanduser(_people_path)
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return False
    pattern = _compile_people(path, stamp)
    return bool(pattern and pattern.search(text))


def sensitive_rules() -> Tuple[Tuple[Any, TaintLabel], ...]:
    """The configured rules, or none. A missing file is not an error."""
    if not _sensitive_path:
        return ()
    path = os.path.expanduser(_sensitive_path)
    try:
        stamp = os.stat(path).st_mtime
    except OSError:
        return ()
    return _compile_rules(path, stamp)


def sink_policy_asks() -> bool:
    """Whether a ``SINK_POLICY`` hit may be put to the owner instead of refused."""
    return _sink_policy_asks


def others_pii_asks() -> bool:
    """Whether a PII hit in a run for someone else goes to the owner's card."""
    return _others_pii_asks


def web_unrestricted(asker: str) -> bool:
    """Whether the owner lets this asker's runs query the web whatever they read."""
    return bool(asker) and asker in _web_unrestricted


def check_taint(tool_name: str, taint: TaintSet) -> Optional[str]:
    """Check if *taint* labels violate the sink policy for *tool_name*.

    Returns a violation description string, or None if clean.
    """
    forbidden = SINK_POLICY.get(tool_name)
    if forbidden is None:
        return None
    violations = taint.labels & forbidden
    if violations:
        labels_str = ", ".join(
            v.value for v in sorted(violations, key=lambda x: x.value)
        )
        return f"Data with labels [{labels_str}] cannot be sent to '{tool_name}'."
    return None


def declassify(taint: TaintSet, remove: TaintLabel, reason: str) -> TaintSet:
    """Remove a taint label with an explicit reason (for audit).

    The *reason* is not stored on the TaintSet itself but should be
    logged externally for accountability.
    """
    return TaintSet(labels=taint.labels - {remove})


def review_matches(text: str, *, force_generic: bool = False) -> Dict[str, int]:
    """Pattern hits, not unique values. Never expose a match or a custom rule."""
    counts: Dict[str, int] = {}
    rules = [(label.value, pattern) for pattern, label in sensitive_rules()]
    if force_generic or _generic_patterns:
        rules.extend(zip(("ssn", "email", "card", "phone"), _PII_PATTERNS))
        rules.extend(("secret", pattern) for pattern in _SECRET_PATTERNS)
    for kind, pattern in rules:
        hits = sum(1 for _ in pattern.finditer(text))
        if hits:
            counts[kind] = counts.get(kind, 0) + hits
    return counts


def auto_detect_taint(text: str) -> TaintSet:
    """Auto-detect taint labels in text content.

    The owner's own list (``security.sensitive_terms_file``) is checked first
    and is the mechanism that knows what is actually sensitive here. The
    built-in SSN/email/card/phone and generic-secret regexes run after it and
    can be turned off with ``security.taint_generic_patterns = false``, which
    is what an owner who has written the list wants: they are a floor for an
    install with no list, and the reason a fetched page carrying any email
    address costs the turn its ``web_search``.
    """
    labels: set[TaintLabel] = set()

    for pattern, label in sensitive_rules():
        if label not in labels and pattern.search(text):
            labels.add(label)

    if _generic_patterns:
        if TaintLabel.PII not in labels:
            for pattern in _PII_PATTERNS:
                if pattern.search(text):
                    labels.add(TaintLabel.PII)
                    break

        if TaintLabel.SECRET not in labels:
            for pattern in _SECRET_PATTERNS:
                if pattern.search(text):
                    labels.add(TaintLabel.SECRET)
                    break

    return TaintSet(labels=frozenset(labels))


def propagate_taint(
    input_taint: TaintSet,
    output_text: str,
) -> TaintSet:
    """Propagate taint: union of input taint with auto-detected output taint."""
    output_taint = auto_detect_taint(output_text)
    return input_taint.union(output_taint)


def is_tracking(security: Any) -> bool:
    """True only for a real ``taint_tracking = True`` (never a mock)."""
    return getattr(security, "taint_tracking", False) is True


def trusts_local_mcp(security: Any) -> bool:
    """True only for a real ``trust_local_mcp = True`` (never a mock)."""
    return getattr(security, "trust_local_mcp", False) is True


def taint_from_metadata(metadata: Optional[Dict[str, Any]]) -> TaintSet:
    """Read the labels ``stamp_external`` wrote; unknown names are ignored."""
    raw = (metadata or {}).get(TAINT_KEY) or ()
    labels: set[TaintLabel] = set()
    for name in raw:
        try:
            labels.add(TaintLabel(name))
        except ValueError:
            continue
    return TaintSet(labels=frozenset(labels))


_injection_scanner: Any = None


def _scanner() -> Any:
    global _injection_scanner
    if _injection_scanner is None:
        from openjarvis.security.injection_scanner import InjectionScanner

        _injection_scanner = InjectionScanner()
    return _injection_scanner


def stamp_external(
    metadata: Dict[str, Any],
    text: str = "",
    *,
    bus: Any = None,
    source: str = "",
) -> TaintSet:
    """Mark *metadata* as EXTERNAL content and scan *text* for injection.

    Called once at every ingest point. The labels land under ``TAINT_KEY`` as
    plain strings so they survive JSON round-trips (events, SQLite rows); any
    injection findings land under ``INJECTION_KEY`` and raise a
    ``SECURITY_ALERT`` on *bus*. Never raises — a scanner failure only means
    the content is stamped but unscanned.
    """
    taint = TaintSet.from_labels(TaintLabel.EXTERNAL).union(auto_detect_taint(text))
    existing = taint_from_metadata(metadata)
    taint = taint.union(existing)
    metadata[TAINT_KEY] = sorted(label.value for label in taint.labels)
    if not text:
        return taint
    try:
        result = _scanner().scan(text)
    except Exception:  # noqa: BLE001 - scanning is a defence layer, not a gate
        logger.debug("Injection scan failed at %s", source, exc_info=True)
        return taint
    if result.is_clean:
        return taint
    patterns: List[str] = sorted({f.pattern_name for f in result.findings})
    metadata[INJECTION_KEY] = {
        "threat_level": result.threat_level.value,
        "patterns": patterns,
    }
    logger.warning(
        "Injection patterns %s in external content from %s", patterns, source
    )
    if bus is not None:
        try:
            from openjarvis.core.events import EventType

            bus.publish(
                EventType.SECURITY_ALERT,
                {
                    "source": "injection_scanner",
                    "origin": source,
                    "threat_level": result.threat_level.value,
                    "patterns": patterns,
                    "content_preview": text[:80],
                },
            )
        except Exception:  # noqa: BLE001
            logger.debug("Failed to emit security alert event", exc_info=True)
    return taint


__all__ = [
    "EXTERNAL_SINKS",
    "INJECTION_KEY",
    "SINK_POLICY",
    "TAINT_KEY",
    "TaintLabel",
    "TaintSet",
    "auto_detect_taint",
    "check_taint",
    "configure_detector",
    "sink_policy_asks",
    "others_pii_asks",
    "web_unrestricted",
    "names_someone",
    "declassify",
    "is_tracking",
    "propagate_taint",
    "sensitive_rules",
    "stamp_external",
    "taint_from_metadata",
    "trusts_local_mcp",
]
