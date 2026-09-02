"""Approval tiers for ACP permission requests — the config side of the bridge.

``session/request_permission`` carries an ACP tool kind (``read``, ``edit``,
``execute``, ...) and, for a shell-shaped call, the command itself. Off, the
bridge parks every request at ``high`` — the safe default this module keeps.
On (``[acp.permissions] enabled = true``), a request is mapped onto the
command classes the approval policy already uses::

    ACP kind ──▶ class (read/write/network/install/destructive) ──▶ tier

and the bars in ``[security.approval_policy]`` — one table, no second
escalation rule — name the highest class each execution context approves
without asking. ``execute`` is classified from ``rawInput.command`` when the
agent sends one, so ``ls`` is a read and ``rm -rf`` is destructive. The class
also picks the tier the parked action carries, which is what decides whether
an approval may be remembered at all: ``low`` asks once, ``high`` never
auto-remembers.

Everything auto-approved here is still answered ``allow_once``: the store
stays the only place a rule is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Dict, Mapping, Optional

from openjarvis.security.approval_policy import (
    AUTONOMOUS,
    CONTEXTS,
    DESTRUCTIVE,
    INSTALL,
    NETWORK,
    NONE,
    READ,
    WRITE,
    auto_approved,
    classify_command,
)
from openjarvis.tools.approval_store import (
    TIER_HIGH,
    TIER_LOW,
    TIER_MEDIUM,
)

#: ACP ``ToolKind`` → command class. An unlisted kind is a write.
KIND_CLASSES: Dict[str, str] = {
    "read": READ,
    "search": READ,
    "think": READ,
    "switch_mode": READ,
    "fetch": NETWORK,
    "edit": WRITE,
    "move": WRITE,
    "execute": WRITE,
    "delete": DESTRUCTIVE,
    "other": WRITE,
}

#: Command class → the tier the parked action carries.
CLASS_TIERS: Dict[str, str] = {
    READ: TIER_LOW,
    WRITE: TIER_MEDIUM,
    NETWORK: TIER_MEDIUM,
    INSTALL: TIER_HIGH,
    DESTRUCTIVE: TIER_HIGH,
}

DEFAULT_BARS: Dict[str, str] = {"interactive": WRITE, "autonomous": READ,
                                "headless": NONE}


def classify_request(
    params: Mapping[str, Any], kinds: Mapping[str, str] = KIND_CLASSES
) -> str:
    """Class of one ``session/request_permission``.

    An ``execute`` kind is judged by the command the agent proposes; without
    one it stays at its mapped class.
    """
    tool_call = params.get("toolCall") or {}
    kind = str(tool_call.get("kind") or "other")
    cls = kinds.get(kind, KIND_CLASSES.get(kind, WRITE))
    if kind != "execute":
        return cls
    raw = tool_call.get("rawInput")
    command = raw.get("command") if isinstance(raw, Mapping) else None
    if not isinstance(command, str) or not command.strip():
        return cls
    return classify_command(command)


def tier_for(cls: str) -> str:
    """Tier a class parks at; an unknown class is treated as a write."""
    return CLASS_TIERS.get(cls, TIER_MEDIUM)


@dataclass(frozen=True)
class ACPPermissionPolicy:
    """Resolved policy for one ACP client: bars, kind map, execution context."""

    enabled: bool = False
    context: str = AUTONOMOUS
    bars: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_BARS))
    kinds: Mapping[str, str] = field(default_factory=lambda: dict(KIND_CLASSES))

    @classmethod
    def from_config(cls, config: Any) -> "ACPPermissionPolicy":
        """Build from a ``JarvisConfig``; the bars come from the shared table."""
        acp = getattr(config, "acp", None)
        perms = getattr(acp, "permissions", None)
        policy = getattr(getattr(config, "security", None), "approval_policy", None)
        bars = {
            name: getattr(policy, name, DEFAULT_BARS[name]) for name in CONTEXTS
        }
        context = str(getattr(perms, "context", AUTONOMOUS) or AUTONOMOUS)
        kinds = dict(KIND_CLASSES)
        kinds.update(
            {str(k): str(v) for k, v in dict(getattr(perms, "kinds", {}) or {}).items()}
        )
        return cls(
            enabled=getattr(perms, "enabled", False) is True,
            context=context if context in CONTEXTS else AUTONOMOUS,
            bars=bars,
            kinds=kinds,
        )

    def classify(self, params: Mapping[str, Any]) -> str:
        return classify_request(params, self.kinds)

    def tier(self, params: Mapping[str, Any]) -> str:
        """Tier the request parks at; off, every request is ``high``."""
        return tier_for(self.classify(params)) if self.enabled else TIER_HIGH

    def auto_allow(self, params: Mapping[str, Any]) -> bool:
        """Whether the request is approved without parking. Off, never."""
        if not self.enabled:
            return False
        return auto_approved(
            SimpleNamespace(**dict(self.bars)), self.context, self.classify(params)
        )


def resolve_policy(config: Any) -> Optional[ACPPermissionPolicy]:
    """Policy for *config*, or ``None`` when ACP permissions stay at #8."""
    policy = ACPPermissionPolicy.from_config(config)
    return policy if policy.enabled else None


__all__ = [
    "CLASS_TIERS",
    "DEFAULT_BARS",
    "KIND_CLASSES",
    "ACPPermissionPolicy",
    "classify_request",
    "resolve_policy",
    "tier_for",
]
