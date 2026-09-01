"""Sender trust tiers — resolved once, at message entry.

A channel message carries the tier of whoever wrote it (``owner``,
``trusted``, ``unknown``), decided from the ``[channel.identity]`` map the
moment the message enters the process and never re-derived downstream. An
``unknown`` sender is a stranger: the content is EXTERNAL, the high-tier
sinks below need an approval on top of the usual ones, and the persona
memory file is kept out of the prompt for that turn.

Off by default: with ``channel.identity.enabled = False`` nothing here runs
and every path behaves exactly as upstream.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, FrozenSet, Optional, Tuple

from openjarvis.security.taint import TaintSet, stamp_external


class TrustTier(str, Enum):
    """Who is speaking. Fixed at ingest, never recomputed."""

    OWNER = "owner"
    TRUSTED = "trusted"
    UNKNOWN = "unknown"


#: Metadata key the resolved tier is written under, so it survives the JSON
#: round-trips a message takes (events, session rows, the message queue).
TRUST_KEY = "trust"

#: Sinks a stranger may only drive after an explicit approval, on top of
#: ``taint.EXTERNAL_SINKS``. These belong here rather than in the taint sink
#: policy because the trigger is who is speaking, not where the bytes came
#: from: an owner-pasted web page is EXTERNAL too, and may still compute.
UNTRUSTED_SINKS: FrozenSet[str] = frozenset(
    {
        "code_interpreter",
        "code_interpreter_docker",
        "repl",
        "apply_patch",
        "docker_shell_exec",
    }
)


def _normalise(value: str) -> str:
    return value.strip().lower()


def identity_config(config: Any) -> Optional[Any]:
    """The ``[channel.identity]`` section when it is enabled, else None."""
    identity = getattr(getattr(config, "channel", None), "identity", None)
    if getattr(identity, "enabled", False) is not True:
        return None
    return identity


def resolve_trust(identity: Any, channel: str, sender: str) -> TrustTier:
    """Map *sender* on *channel* to a tier via the configured lists.

    An entry matches either the bare sender id (``"alex@example.com"``) or the
    channel-qualified form (``"discord:12345"``); comparison is
    case-insensitive. Anything unlisted is a stranger.
    """
    candidates = {_normalise(sender), _normalise(f"{channel}:{sender}")}
    candidates.discard(":")
    for tier in (TrustTier.OWNER, TrustTier.TRUSTED):
        listed = getattr(identity, tier.value, None) or ()
        if any(_normalise(str(entry)) in candidates for entry in listed):
            return tier
    return TrustTier.UNKNOWN


def stamp_trust(
    config: Any,
    *,
    channel: str,
    sender: str,
    content: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    bus: Any = None,
) -> Optional[Tuple[TrustTier, Optional[TaintSet]]]:
    """Resolve *sender*'s tier at entry and record it on *metadata*.

    Returns ``None`` when the feature is off (upstream behaviour). Otherwise
    returns the tier and, for a stranger, the EXTERNAL taint set that
    :func:`taint.stamp_external` just wrote — the same stamp every other
    ingest point uses, so injection scanning happens here too.
    """
    identity = identity_config(config)
    if identity is None:
        return None
    tier = resolve_trust(identity, channel, sender)
    meta = metadata if isinstance(metadata, dict) else {}
    meta[TRUST_KEY] = tier.value
    if tier is not TrustTier.UNKNOWN:
        return tier, None
    taint = stamp_external(meta, content, bus=bus, source=f"channel:{channel}")
    return tier, taint


def apply_lane_trust(
    executor: Any, tier: TrustTier, taint: Optional[TaintSet]
) -> None:
    """Seed *executor*'s lane with the tier (and a stranger's taint).

    The tier is set unconditionally so a later owner message clears a
    stranger's widened sink set. The taint set opens a fresh lane, the same
    per-message reset patch #4's ingest points do.
    """
    if executor is None:
        return
    executor.lane_trust = tier.value
    if taint is None:
        return
    executor.taint_tracking = True
    executor.reset_taint(taint)


def apply_private_session(agent: Any, tier: TrustTier) -> None:
    """OpenClaw private-session rule: a stranger never sees MEMORY.md.

    No-op for an agent without a
    :class:`~openjarvis.prompt.builder.SystemPromptBuilder`.
    """
    builder = getattr(agent, "_prompt_builder", None)
    if builder is None or not hasattr(builder, "private_session"):
        return
    builder.private_session = tier is TrustTier.UNKNOWN


__all__ = [
    "TRUST_KEY",
    "UNTRUSTED_SINKS",
    "TrustTier",
    "apply_lane_trust",
    "apply_private_session",
    "identity_config",
    "resolve_trust",
    "stamp_trust",
]
