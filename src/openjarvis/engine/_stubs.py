"""ABC for inference engine backends.

Adapted from IPW's ``InferenceClient`` at ``src/ipw/clients/base.py``.
Phase 1 will provide concrete implementations (vLLM, Ollama, etc.).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from openjarvis.core.types import Message


class QueueStatus(str):
    """An empty token from ``stream()`` saying the request waits in a queue.

    Empty, so a consumer that joins or ``if token:``-tests tokens never sees
    it; ``ahead`` is the number of requests in front (0 = next). ``detail`` is
    the door's ``: queue-detail`` JSON (why it waits), empty from an older door.
    """

    ahead: int
    detail: Dict[str, Any]

    def __new__(
        cls, ahead: int, detail: Optional[Dict[str, Any]] = None
    ) -> "QueueStatus":
        obj = super().__new__(cls, "")
        obj.ahead = ahead
        obj.detail = detail or {}
        return obj


# Set around a blocking ``generate()`` call chain (a context copied into
# ``asyncio.to_thread``) so the engine streams the request and reports the
# door's queue position, which a non-streamed request never receives.
queue_listener: ContextVar[Callable[[QueueStatus], None] | None] = ContextVar(
    "queue_listener", default=None
)

# Set beside ``queue_listener``: the engine streams the request and hands each
# content delta to this callback as it arrives, so an agent turn shows its answer
# token by token instead of after the whole loop.
token_listener: ContextVar[Callable[[str], None] | None] = ContextVar(
    "token_listener", default=None
)

# A handler sets this to an empty list before a chat; the engine puts the model
# the response itself names there, when it differs from the one requested, so a
# stable alias (``local``) is reported as the model that answered this request.
answered_model: ContextVar[list[str] | None] = ContextVar(
    "answered_model", default=None
)


def note_answered_model(requested: str, answered: object) -> None:
    """Record the response's ``model`` for the handler, when it names another."""
    slot = answered_model.get()
    if slot is None or not isinstance(answered, str):
        return
    if answered not in ("", requested):
        slot[:] = [answered]


# A handler sets this to an empty dict before a chat; the engine puts the token
# counts the backend reported for a streamed answer there. ``stream`` yields text
# alone, so this is how they reach the finish chunk.
answered_usage: ContextVar[dict[str, int] | None] = ContextVar(
    "answered_usage", default=None
)


def note_answered_usage(usage: object) -> None:
    """Record the backend's own token counts for the handler; nothing is estimated."""
    slot = answered_usage.get()
    if slot is None or not isinstance(usage, dict):
        return
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        if isinstance(usage.get(key), int):
            slot[key] = usage[key]


@dataclass(slots=True)
class StreamChunk:
    """A single chunk from a streaming LLM response.

    Used by ``stream_full()`` to yield rich streaming data including
    tool_calls fragments and finish_reason, unlike ``stream()`` which
    only yields plain content strings.

    ``content_blocks`` and ``tool_results`` are aggregate fields emitted
    once at end-of-stream so streaming callers reach parity with the
    non-streaming ``generate()`` return shape.
    """

    content: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    finish_reason: Optional[str] = None
    usage: Optional[Dict[str, Any]] = None
    content_blocks: Optional[List[Dict[str, Any]]] = None
    tool_results: Optional[List[Dict[str, Any]]] = None


@dataclass(slots=True)
class ResponseFormat:
    """Structured output configuration for inference engines.

    Attributes:
        type: The response format type. ``"json_object"`` enables JSON mode
            (the model returns valid JSON). ``"json_schema"`` enables structured
            output constrained to a specific JSON Schema.
        schema: A JSON Schema dict used when *type* is ``"json_schema"``.
            Ignored for ``"json_object"`` mode.
    """

    type: str = "json_object"
    schema: Optional[Dict[str, Any]] = field(default=None)


class InferenceEngine(ABC):
    """Base class for all inference engine backends.

    Subclasses must be registered via
    ``@EngineRegistry.register("name")`` to become discoverable.
    """

    engine_id: str
    is_cloud: bool = False

    @abstractmethod
    def generate(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Synchronous completion — returns a dict with ``content`` and ``usage``."""

    @abstractmethod
    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Yield token strings as they are generated."""
        # NOTE: must contain a yield to satisfy the type checker
        yield ""  # pragma: no cover

    async def stream_full(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator["StreamChunk"]:
        """Yield full StreamChunks including tool_calls and finish_reason.

        Default implementation wraps ``stream()`` for backward compatibility.
        Engines with native tool-call streaming should override this.
        """
        async for token in self.stream(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        ):
            yield StreamChunk(content=token)
        yield StreamChunk(finish_reason="stop")

    @abstractmethod
    def list_models(self) -> List[str]:
        """Return identifiers of models available on this engine."""

    @abstractmethod
    def health(self) -> bool:
        """Return ``True`` when the engine is reachable and healthy."""

    def can_serve(self, model: str) -> bool:
        """Return ``True`` if this engine can serve *model*.

        Defaults to ``True``: local engines accept any model id (whether a
        specific model is *installed* is a separate concern from engine
        selection). Engines that multiplex provider-specific clients (e.g.
        the cloud engine) override this so selection can skip an engine whose
        client for the model's provider isn't configured (see #532).
        """
        return True

    def context_length(self, model: str) -> int | None:
        """Tokens *model* holds, when the engine's server says; None if unknown."""
        return None

    def model_name(self, model: str) -> str | None:
        """Display name the engine's server gives *model*, when it says."""
        return None

    def close(self) -> None:
        """Release resources (HTTP clients, connections, threads, etc.)."""

    def prepare(self, model: str) -> None:
        """Optional warm-up hook called before the first request."""


__all__ = ["InferenceEngine", "ResponseFormat", "StreamChunk"]
