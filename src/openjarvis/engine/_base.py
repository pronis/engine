"""Shared engine utilities and re-exports."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Dict, List

from openjarvis.core.types import Message
from openjarvis.engine._stubs import InferenceEngine


class EngineConnectionError(Exception):
    """Raised when an engine is unreachable or answered an HTTP error.

    ``status`` is that HTTP status, and ``code`` the OpenAI-shaped body's
    ``error.code`` (a Pronis door names its refusal there, e.g. ``owner_busy``), or
    ``unreachable``; the chat stream hands both to the app, which words them in
    the user's language.
    """

    def __init__(
        self, message: str = "", *, status: int | None = None, code: str = ""
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class ModelConsentError(EngineConnectionError):
    """A blocked private model call, with only a local, client-safe reason."""

    def __init__(self, decision: str = "unavailable") -> None:
        reason, message = {
            "denied": (
                "denied",
                "Sharing was denied, so we blocked this send. "
                "To continue, use a model on your devices.",
            ),
            "expired": (
                "expired",
                "Approval expired, so we blocked this send. "
                "Start a new turn and answer the new card "
                "if you still want to share it.",
            ),
            "no_approver": (
                "no_approver",
                "No approver is configured, so we blocked this send. "
                "Use a model on your devices or configure "
                "security.always_ask_approvers.",
            ),
        }.get(decision, (
            "unavailable", "Could not confirm sharing, so we blocked this send. "
            "Use a model on your devices or try again to request approval.",
        ))
        super().__init__(message, code=f"model_consent_{reason}")


def error_code(detail: str) -> str:
    """``error.code`` (else ``error.type``) of an OpenAI-shaped error body, or ""."""
    try:
        err = json.loads(detail).get("error")
    except (ValueError, AttributeError):
        return ""
    code = (err.get("code") or err.get("type")) if isinstance(err, dict) else None
    return code if isinstance(code, str) else ""


class EngineContextLengthError(EngineConnectionError):
    """The prompt exceeds the served model's maximum context window.

    Subclasses ``EngineConnectionError`` so existing ``except
    EngineConnectionError`` handlers keep catching it, while callers that want a
    distinct, user-facing "conversation too long" message can branch on this type
    (or the ``is_context_length_error`` marker) instead of surfacing a generic
    engine failure.
    """

    is_context_length_error: bool = True


# Substrings that identify an error body as a context-window overflow (vLLM,
# SGLang, and OpenAI-compatible servers phrase this a few different ways).
# Every marker is anchored on "context" on purpose: generic phrases like
# "please reduce" or "too many tokens" also appear in unrelated 400 bodies
# (max_tokens validation, rate limiting, oversized images) and would
# misclassify those as "conversation too long".
CONTEXT_LENGTH_MARKERS = (
    "context length",
    "maximum context",
    "context window",
    "maximum_context",
    "context_length_exceeded",
)


def looks_like_context_length_error(text: str) -> bool:
    """True when *text* reads like a context-window overflow error.

    The single shared heuristic for recognizing vendor context-overflow
    phrasings — used by the engine layer (typing upstream 400s), agent error
    classification, and the server stream bridge, so a new vendor phrasing
    only ever needs to be added here.
    """
    low = (text or "").lower()
    return any(marker in low for marker in CONTEXT_LENGTH_MARKERS)


_REASONING_METADATA_KEYS = ("reasoning_content", "thinking")


def _message_estimated_chars(message: Message) -> int:
    parts = [message.text]
    for key in _REASONING_METADATA_KEYS:
        value = message.metadata.get(key)
        if isinstance(value, str):
            parts.append(value)
    for tc in message.tool_calls or []:
        parts.extend((tc.id, tc.name, tc.arguments))
    if message.tool_call_id:
        parts.append(message.tool_call_id)
    return sum(len(part) for part in parts)


_DATA_URL_PREFIX = "data:"


def _image_url(image: str) -> str:
    """A picture as an OpenAI ``image_url``: data URLs as sent, bare base64
    (the CLI's ``--image``) labelled JPEG, which servers sniff past anyway."""
    if image.startswith(_DATA_URL_PREFIX):
        return image
    return f"data:image/jpeg;base64,{image}"


def _bare_base64(image: str) -> str:
    return image.split(",", 1)[1] if image.startswith(_DATA_URL_PREFIX) else image


def messages_to_dicts(
    messages: Sequence[Message], *, ollama_images: bool = False
) -> List[Dict[str, Any]]:
    """Convert ``Message`` objects to OpenAI-format dicts.

    A message's pictures become ``image_url`` content parts, or, with
    *ollama_images*, the bare base64 ``images`` array Ollama's /api/chat reads.
    """
    out: List[Dict[str, Any]] = []
    for m in messages:
        d: Dict[str, Any] = {"role": m.role.value, "content": m.content}
        if m.name:
            d["name"] = m.name
        if m.tool_calls:
            d["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": tc.arguments,
                    },
                }
                for tc in m.tool_calls
            ]
        if m.tool_call_id:
            d["tool_call_id"] = m.tool_call_id
        if m.images and ollama_images:
            d["images"] = [_bare_base64(i) for i in m.images]
        elif m.images:
            d["content"] = [{"type": "text", "text": m.text}] + [
                {"type": "image_url", "image_url": {"url": _image_url(i)}}
                for i in m.images
            ]
        out.append(d)
    return out


def estimate_prompt_tokens(messages: Sequence[Message]) -> int:
    """Estimate full prompt token count from message content.

    Ollama's ``prompt_eval_count`` may report only *newly evaluated*
    tokens when KV-cache hits occur, under-counting the system prompt
    and earlier conversation turns.  This helper provides a
    cache-agnostic estimate so that downstream cost / FLOPs / energy
    calculations reflect the true prompt size — matching what a cloud
    provider would charge.

    Uses ~4 characters per token (standard BPE average for English) plus
    a small per-message overhead for role markers and separators. Counts
    content, reasoning metadata, tool-call payloads, and tool result IDs
    because all are replayed into later prompt turns when present.
    """
    total_chars = sum(_message_estimated_chars(m) for m in messages)
    # ~4 tokens overhead per message for role markers / separators
    overhead = len(messages) * 4
    return max(1, total_chars // 4 + overhead)


__all__ = [
    "CONTEXT_LENGTH_MARKERS",
    "EngineConnectionError",
    "EngineContextLengthError",
    "InferenceEngine",
    "estimate_prompt_tokens",
    "looks_like_context_length_error",
    "messages_to_dicts",
]
