"""ChannelAgent — bridge between messaging channels and AI agents.

Routes incoming :class:`~openjarvis.channels._stubs.ChannelMessage` objects
to an agent, classifies queries as "quick" or "deep", and delivers responses
either inline or as a preview with an escalation link to a full report.
"""

from __future__ import annotations

import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from typing import Any, Optional

from openjarvis.channels._stubs import BaseChannel, ChannelMessage

# ---------------------------------------------------------------------------
# Query classifier
# ---------------------------------------------------------------------------

_QUICK_PREFIXES = re.compile(
    r"^(when\b|where\b|find\b|who\b|what's\b)",
    re.IGNORECASE,
)

_DEEP_KEYWORDS = re.compile(
    r"\b(summarize|research|context|compare|analyze|overview|timeline|history)\b",
    re.IGNORECASE,
)

_TIME_RANGE = re.compile(
    r"\blast\s+(week|month|quarter|year)\b",
    re.IGNORECASE,
)


def classify_query(text: str) -> str:
    """Return ``'quick'`` or ``'deep'`` based on heuristics.

    Deep signals take priority over quick signals.  A query is classified as
    deep if it contains deep keywords, a time-range phrase, or is longer than
    20 words.  Otherwise it is quick.
    """
    words = text.split()
    if _DEEP_KEYWORDS.search(text):
        return "deep"
    if _TIME_RANGE.search(text):
        return "deep"
    if len(words) > 20:
        return "deep"
    return "quick"


# ---------------------------------------------------------------------------
# ChannelAgent
# ---------------------------------------------------------------------------

_ESCALATION_TEMPLATE = "{preview}...\n\n---\nFull report ready — open in OpenJarvis:\nopenjarvis://research/{session_id}"
_LONG_RESPONSE_THRESHOLD = 500


class ChannelAgent:
    """Bridge between a :class:`BaseChannel` and an agent.

    On each incoming message the agent is invoked in a background thread so
    that :meth:`_handle_message` never blocks the channel's event loop.
    Quick queries with short responses are delivered inline; deep queries or
    long responses trigger a preview + escalation link.

    Parameters
    ----------
    channel:
        A connected :class:`BaseChannel` instance.
    agent:
        Any object that exposes a ``run(input: str) -> AgentResult``-compatible
        method (typically a :class:`~openjarvis.agents._stubs.BaseAgent`
        subclass).
    max_workers:
        Size of the background :class:`~concurrent.futures.ThreadPoolExecutor`.
    """

    def __init__(
        self,
        channel: BaseChannel,
        agent: Any,
        *,
        max_workers: int = 2,
        taint_tracking: bool = False,
        config: Any = None,
    ) -> None:
        self._channel = channel
        self._agent = agent
        self._taint_tracking = taint_tracking
        self._config = config
        self._pool = ThreadPoolExecutor(max_workers=max_workers)
        self._lane_lock = threading.RLock()

        # ``security.approval_policy``: a request parked from this channel is
        # announced on it and answered by a typed yes / always / no.
        from openjarvis.security.approval_policy import is_policy_on

        self._policy_on = is_policy_on(getattr(config, "security", None))
        self._reply_pool = (
            ThreadPoolExecutor(max_workers=1) if self._policy_on else None
        )
        bus = getattr(agent, "_bus", None)
        if self._policy_on and bus is not None:
            from openjarvis.core.events import EventType

            bus.subscribe(EventType.APPROVAL_REQUESTED, self._on_approval_requested)
        channel.on_message(self._handle_message)

    def _on_approval_requested(self, event) -> None:  # noqa: ANN001
        from openjarvis.security.approval_gate import store_for
        from openjarvis.security.approval_policy import approval_card

        store = store_for(getattr(self._agent, "_executor", None))
        action = store.get_action((event.data or {}).get("id", ""))
        payload = action.payload if action is not None else {}
        if payload.get("origin_channel") == getattr(self._channel, "channel_id", ""):
            self._channel.send(
                payload.get("origin_conversation", ""), approval_card(action)
            )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _handle_message(self, msg: ChannelMessage) -> Optional[str]:
        """Submit *msg* to the background pool and return ``None`` immediately."""
        if self._reply_pool is not None:
            from openjarvis.security.approval_policy import parse_answer

            if parse_answer(msg.content) is not None:
                # The agent workers may be waiting for this answer or the lane
                # lock. Only try approval routing here, never run the agent.
                self._reply_pool.submit(self._process_message, msg, approval_only=True)
                return None
        self._pool.submit(self._process_message, msg)
        return None

    def _process_message(
        self, msg: ChannelMessage, *, approval_only: bool = False,
    ) -> None:
        """Classify, run the agent, and reply to the channel."""
        executor = getattr(self._agent, "_executor", None)
        from openjarvis.security.trust import stamp_trust

        # Trust is fixed here, at entry, and nowhere else: a stranger's turn
        # runs tainted, with the high-tier sinks gated and MEMORY.md out of
        # the prompt. No-op unless ``channel.identity`` is enabled.
        resolved = None
        if self._config is not None:
            resolved = stamp_trust(
                self._config,
                channel=msg.channel,
                sender=msg.sender,
                content=msg.content,
                metadata=msg.metadata,
                bus=getattr(self._agent, "_bus", None),
            )
            if resolved is not None:
                msg.trust = resolved[0].value

        taint = None
        if self._taint_tracking:
            # Whoever wrote this message is not the owner: stamp it at entry
            # and seed the agent's lane so its tools inherit the label.
            from openjarvis.security.taint import stamp_external

            taint = stamp_external(
                msg.metadata,
                msg.content,
                bus=getattr(self._agent, "_bus", None),
                source=f"channel:{msg.channel}",
            )

        if self._policy_on:
            from openjarvis.security.approval_gate import store_for
            from openjarvis.security.approval_policy import answer_from_channel

            answered = answer_from_channel(
                store_for(executor),
                channel=msg.channel,
                sender=msg.sender,
                text=msg.content,
                trust=resolved[0].value if resolved is not None else "",
            )
            if answered is not None:
                self._channel.send(
                    msg.conversation_id, answered, conversation_id=msg.message_id
                )
                return

        if approval_only:
            # Not authorized, or no matching request: ordinary chat, with
            # the trust/taint already stamped once at entry.
            self._pool.submit(self._run_message, msg, executor, resolved, taint)
        else:
            self._run_message(msg, executor, resolved, taint)

    def _run_message(self, msg: ChannelMessage, executor, resolved, taint) -> None:
        from openjarvis.security import model_egress
        from openjarvis.security.approval_policy import channel_origin
        from openjarvis.security.trust import apply_lane_trust, apply_private_session

        query_type = classify_query(msg.content)
        session_id = msg.session_id or uuid.uuid4().hex[:16]
        try:
            # One invocation owns this shared executor's mutable taint/trust.
            # Approval replies above must not wait for the in-flight agent.
            with (
                self._lane_lock if executor is not None else nullcontext(),
                channel_origin(msg.channel, msg.sender, msg.conversation_id),
            ):
                if resolved is not None:
                    tier, tier_taint = resolved
                    apply_lane_trust(executor, tier, tier_taint)
                    apply_private_session(self._agent, tier)
                if taint is not None and executor is not None:
                    executor.taint_tracking = True
                    executor.reset_taint(taint)
                with model_egress.turn(executor, fresh=True):
                    result = self._agent.run(msg.content)
            response_text: str = getattr(result, "content", str(result))
        except Exception as exc:  # noqa: BLE001
            friendly = (
                f"Sorry, I ran into an error while processing your request: {exc}"
            )
            # First positional arg is the DESTINATION (per-adapter native
            # ID — Discord channel ID, Slack channel ID, etc.); not the
            # channel TYPE label. The `conversation_id=` kwarg is the
            # native message ID for reply threading (per DiscordChannel
            # / SlackChannel / etc. send() contract — see #459).
            self._channel.send(
                msg.conversation_id,
                friendly,
                conversation_id=msg.message_id,
            )
            return

        is_long = len(response_text) > _LONG_RESPONSE_THRESHOLD

        if query_type == "deep" or is_long:
            preview = response_text[:_LONG_RESPONSE_THRESHOLD]
            reply = _ESCALATION_TEMPLATE.format(
                preview=preview,
                session_id=session_id,
            )
        else:
            reply = response_text

        # Same field-mapping as the error path above (#459).
        self._channel.send(
            msg.conversation_id,
            reply,
            conversation_id=msg.message_id,
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """Drain approval routing before closing the ordinary chat pool."""
        if self._reply_pool is not None:
            self._reply_pool.shutdown(wait=True)
        self._pool.shutdown(wait=True)


__all__ = ["ChannelAgent", "classify_query"]
