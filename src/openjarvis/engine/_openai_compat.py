"""Shared base for OpenAI-compatible ``/v1/`` engines."""

from __future__ import annotations

import contextlib
import json
import logging
import zlib
from collections.abc import AsyncIterator, Sequence
from typing import Any, Dict, List, Literal

import httpx

from openjarvis.core.types import Message
from openjarvis.engine._base import (
    EngineConnectionError,
    EngineContextLengthError,
    InferenceEngine,
    ModelConsentError,
    error_code,
    estimate_prompt_tokens,
    messages_to_dicts,
)
from openjarvis.engine._http_async import (
    STREAM_TRANSPORT_ERRORS,
    AsyncHTTPEngineMixin,
    bounded_timeout,
)
from openjarvis.engine._stubs import (
    QueueStatus,
    StreamChunk,
    answered_usage,
    note_answered_model,
    note_answered_usage,
    queue_listener,
    token_listener,
)
from openjarvis.intelligence.model_catalog import resolve_model_id_for_engine
from openjarvis.security import model_egress

logger = logging.getLogger(__name__)


def _queued_ahead(line: str) -> int | None:
    """The place in the shared door's queue from its ``: queued <n>`` comment."""
    if line.startswith(": queued "):
        try:
            return int(line[len(": queued ") :])
        except ValueError:
            return None
    return None


def _queue_detail(line: str) -> dict | None:
    """The door's ``: queue-detail {json}`` comment: why the request waits."""
    if line.startswith(": queue-detail "):
        try:
            detail = json.loads(line[len(": queue-detail ") :])
        except ValueError:
            return None
        return detail if isinstance(detail, dict) else None
    return None


def _raise_error_frame(chunk: dict) -> None:
    """A ``{"error": {...}}`` frame (e.g. the door's ``queue_timeout``) is a failure."""
    err = chunk.get("error")
    if err:
        msg = err.get("message") if isinstance(err, dict) else str(err)
        kind = err.get("type") if isinstance(err, dict) else None
        code = (err.get("code") or kind) if isinstance(err, dict) else None
        status = err.get("status") if isinstance(err, dict) else None
        raise EngineConnectionError(
            f"{msg or 'the engine reported an error'}" + (f" ({kind})" if kind else ""),
            code=code if isinstance(code, str) else "",
            status=status if isinstance(status, int) and 400 <= status <= 599 else None,
        )


class _StreamFrames:
    """Require an explicit end, but keep reading usage after a finish reason."""

    def __init__(self) -> None:
        self.finished = False

    def parse(self, line: str) -> dict | Literal["[DONE]"] | None:
        if not line.startswith("data:"):
            return None
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            self.finished = True
            return "[DONE]"
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            return None
        _raise_error_frame(chunk)
        if (chunk.get("choices") or [{}])[0].get("finish_reason"):
            self.finished = True
        return chunk

    def require_finish(self) -> None:
        if not self.finished:
            raise EngineConnectionError(
                "The model stream ended before the reply was complete.",
                code="incomplete_response",
                status=502,
            )


RUNAWAY_NOTE = "\n\n(Stopped here: the answer had started to repeat itself.)"


class _Runaway:
    """Sees a model that says the same few sentences over and over.

    It does so until its token limit: minutes of a shared box for pages of filler
    (three times in one chat, 2026-12-30). Repeated text packs to almost nothing.
    Measured on 12,000 characters: those answers 0.03 to 0.055 of their size, the
    most uniform real code and tables from 0.058, ordinary prose 0.3 and up.
    """

    WINDOW = 12_000
    EVERY = 1_000
    SHARE = 0.056

    def __init__(self) -> None:
        self._tail = ""
        self._fresh = 0

    def add(self, text: str) -> bool:
        """Takes the next piece of the answer; True once the answer only repeats."""
        self._tail = (self._tail + text)[-self.WINDOW :]
        self._fresh += len(text)
        if len(self._tail) < self.WINDOW or self._fresh < self.EVERY:
            return False
        self._fresh = 0
        raw = self._tail.encode()
        return len(zlib.compress(raw)) < self.SHARE * len(raw)


def _assemble_stream(chunks: list[dict]) -> dict:
    """Fold streamed chunks into the body a non-streamed response would carry."""
    data: Dict[str, Any] = {}
    content: List[str] = []
    calls: Dict[int, Dict[str, Any]] = {}
    finish = None
    for chunk in chunks:
        for key in ("model", "usage"):
            if chunk.get(key):
                data[key] = chunk[key]
        choice = (chunk.get("choices") or [{}])[0]
        delta = choice.get("delta") or {}
        if delta.get("content"):
            content.append(delta["content"])
        for tc in delta.get("tool_calls") or []:
            slot = calls.setdefault(
                tc.get("index", 0),
                {"id": "", "function": {"name": "", "arguments": ""}},
            )
            slot["id"] = tc.get("id") or slot["id"]
            fn = tc.get("function") or {}
            slot["function"]["name"] += fn.get("name") or ""
            slot["function"]["arguments"] += fn.get("arguments") or ""
        finish = choice.get("finish_reason") or finish
    if content or calls or finish:
        message: Dict[str, Any] = {"content": "".join(content)}
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        data["choices"] = [{"message": message, "finish_reason": finish or "stop"}]
    return data



async def _open_chat_stream(
    stack: contextlib.AsyncExitStack,
    client: httpx.AsyncClient,
    url: str,
    payload: Dict[str, Any],
    model: str,
) -> httpx.Response:
    """Open the streamed chat; again after the owner's yes to a private refusal.

    context keeps a conversation holding private material on the owner's
    computers until the owner approves it on a card (``model_egress``).
    """
    # Pin the actual URL for both the refused call and its exact retry.
    recipient = str(client.build_request("POST", url).url)
    headers = model_egress.headers(model, payload, recipient=recipient)
    resp = await stack.enter_async_context(
        client.stream("POST", recipient, json=payload, headers=headers)
    )
    if resp.is_success:
        return resp
    await resp.aread()
    if not model_egress.refused(resp.status_code, resp.text):
        return resp
    # The card blocks until the owner answers: off the event loop, in this context.
    pending = model_egress.request(model, payload, recipient=recipient)
    if pending is None or model_egress.PRIVATE_OK_HEADER in headers:
        raise ModelConsentError()
    await resp.aclose()
    headers = pending.retry_headers(await pending.confirm_async())
    resp = await stack.enter_async_context(
        client.stream("POST", recipient, json=payload, headers=headers)
    )
    if resp.status_code == 403:
        await resp.aread()
        if model_egress.refused(resp.status_code, resp.text):
            raise ModelConsentError()
    return resp

class _OpenAICompatibleEngine(AsyncHTTPEngineMixin, InferenceEngine):
    """Base for engines that serve the OpenAI ``/v1/chat/completions`` API."""

    # vLLM/SGLang report context-window overflows in 400 bodies; the shared
    # ``_raise_stream_http_error`` types those as ``EngineContextLengthError``.
    _stream_400_signals_context_length = True

    engine_id: str = ""
    _default_host: str = "http://localhost:8000"
    _api_prefix: str = "/v1"

    def __init__(
        self,
        host: str | None = None,
        *,
        api_key: str | None = None,
        timeout: float = 600.0,
    ) -> None:
        import os

        # Sanitize the engine id for env-var lookup ("openai-compat" ->
        # "OPENAI_COMPAT_..."); shells cannot set hyphenated variable names.
        env_prefix = self.engine_id.upper().replace("-", "_")
        self._host = (
            host or os.environ.get(f"{env_prefix}_HOST") or self._default_host
        ).rstrip("/")
        # A base saved with its "/v1" (the app's form shows one) would ask "/v1/v1/...".
        if self._api_prefix and self._host.endswith(self._api_prefix):
            self._host = self._host[: -len(self._api_prefix)]
        # Bearer auth for endpoints started with e.g. ``vllm serve --api-key``.
        # Setting it on the client covers generate/stream/stream_full/
        # list_models/health alike; ``None`` keeps requests header-free.
        self._api_key = api_key or os.environ.get(f"{env_prefix}_API_KEY") or None
        headers = (
            {"Authorization": f"Bearer {self._api_key}"} if self._api_key else None
        )
        # Used by the shared async streaming plumbing (AsyncHTTPEngineMixin) so
        # the bounded request timeout is applied to streaming reads, not just
        # the synchronous methods (a wedged token read fails at ``timeout``
        # rather than hanging the caller for the httpx default).
        self._timeout = timeout
        self._headers = headers
        # Injection seam for tests: an ``httpx.MockTransport`` swapped in here lets
        # the async stream path be exercised with a mocked transport and no real
        # server. ``None`` in production so httpx uses its default networking.
        self._async_transport: httpx.AsyncBaseTransport | None = None
        self._client = httpx.Client(
            base_url=self._host, timeout=bounded_timeout(timeout), headers=headers
        )

    # -- InferenceEngine interface ------------------------------------------

    def _transport_error(self, exc: httpx.TransportError) -> EngineConnectionError:
        if isinstance(exc, httpx.ReadTimeout):
            return EngineConnectionError(
                f"{self.engine_id} timed out waiting for the model's response",
                code="read_timeout",
            )
        return EngineConnectionError(
            f"{self.engine_id} engine not reachable at {self._host}", code="unreachable"
        )

    def _resolve_model_id(self, model: str) -> str:
        return resolve_model_id_for_engine(model, self.engine_id)

    def generate(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        think = kwargs.pop("think", None)
        payload: Dict[str, Any] = {
            "model": self._resolve_model_id(model),
            "messages": messages_to_dicts(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            **kwargs,
        }
        if think is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": think}
        # Default to tool_choice=auto when tools are provided
        if "tools" in payload and "tool_choice" not in payload:
            payload["tool_choice"] = "auto"
        listener = queue_listener.get()
        on_token = token_listener.get()
        if listener or on_token:
            # Only a streamed request gets the door's ``: queued <n>`` comments.
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}

        url = f"{self._api_prefix}/chat/completions"
        client = self._client
        recipient = str(client.build_request("POST", url).url)

        def post(said: Dict[str, str]) -> httpx.Response | dict:
            if not (listener or on_token):
                return client.post(recipient, json=payload, headers=said)
            chunks: list[dict] = []
            with client.stream("POST", recipient, json=payload, headers=said) as r:
                if not r.is_success:
                    r.read()
                    return r
                detail = None
                frames = _StreamFrames()
                runaway = _Runaway()
                for line in r.iter_lines():
                    detail = _queue_detail(line) or detail
                    ahead = _queued_ahead(line)
                    if ahead is not None:
                        if listener:
                            listener(QueueStatus(ahead, detail))
                        continue
                    chunk = frames.parse(line)
                    if chunk == "[DONE]":
                        break
                    if chunk is not None:
                        chunks.append(chunk)
                        delta = ((chunk.get("choices") or [{}])[0].get("delta")) or {}
                        if on_token and delta.get("content"):
                            on_token(delta["content"])
                        if runaway.add(delta.get("content") or ""):
                            # Leaving the stream hangs up, which stops the model.
                            if on_token:
                                on_token(RUNAWAY_NOTE)
                            end = {"delta": {"content": RUNAWAY_NOTE}}
                            end["finish_reason"] = "stop"
                            chunks.append({"choices": [end]})
                            break
                else:
                    frames.require_finish()
            return _assemble_stream(chunks)

        def post_with_consent() -> httpx.Response | dict:
            said = model_egress.headers(model, payload, recipient=recipient)
            resp = post(said)
            # context keeps a private conversation on the owner's computers until he
            # says yes on a card; then the same call goes again (model_egress, G4).
            if (
                isinstance(resp, httpx.Response)
                and model_egress.refused(resp.status_code, resp.text)
            ):
                pending = model_egress.request(model, payload, recipient=recipient)
                if pending is None or model_egress.PRIVATE_OK_HEADER in said:
                    raise ModelConsentError()
                resp = post(pending.retry_headers(pending.confirm()))
                if isinstance(resp, httpx.Response) and model_egress.refused(
                    resp.status_code, resp.text,
                ):
                    raise ModelConsentError()
            return resp

        try:
            resp = post_with_consent()
            if isinstance(resp, httpx.Response):
                if resp.status_code == 400 and "tools" in payload:
                    payload.pop("tools", None)
                    payload.pop("tool_choice", None)
                    resp = post_with_consent()
                if isinstance(resp, httpx.Response):
                    resp.raise_for_status()
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise self._transport_error(exc) from exc
        except httpx.HTTPStatusError as exc:
            error_detail = exc.response.text.strip()
            if exc.response.status_code == 404:
                detail_suffix = (
                    f" Response body: {error_detail}" if error_detail else ""
                )
                raise EngineConnectionError(
                    f"{self.engine_id} engine at {self._host} returned 404 for "
                    f"{self._api_prefix}/chat/completions. Make sure this port "
                    "is running an OpenAI-compatible chat server, not another "
                    f"local web service.{detail_suffix}"
                ) from exc
            detail_suffix = f": {error_detail}" if error_detail else ""
            raise EngineConnectionError(
                f"{self.engine_id} engine at {self._host} returned HTTP "
                f"{exc.response.status_code}{detail_suffix}",
                status=exc.response.status_code,
                code=error_code(error_detail),
            ) from exc
        data = resp if isinstance(resp, dict) else resp.json()
        note_answered_model(model, data.get("model"))
        choices = data.get("choices", [])
        if not choices:
            return {
                "content": "",
                "usage": data.get("usage", {}),
                "model": data.get("model", model),
                "finish_reason": "error",
            }
        choice = choices[0]
        usage = data.get("usage", {})
        # Ensure prompt_tokens reflects the full prompt size (including
        # system prompt and all conversation history).
        # OpenAI-compat APIs (vLLM, SGLang) report full counts — KV
        # caching is transparent, so evaluated == full.
        reported_prompt = usage.get("prompt_tokens", 0)
        estimated_prompt = estimate_prompt_tokens(messages)
        prompt_tokens = max(reported_prompt, estimated_prompt)
        completion_tokens = usage.get("completion_tokens", 0)
        result: Dict[str, Any] = {
            "content": choice["message"].get("content") or "",
            "usage": {
                "prompt_tokens": prompt_tokens,
                "prompt_tokens_evaluated": reported_prompt or prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
            "model": data.get("model", model),
            "finish_reason": choice.get("finish_reason", "stop"),
        }
        # Extract tool calls if present
        raw_tool_calls = choice["message"].get("tool_calls", [])
        if raw_tool_calls:
            result["tool_calls"] = [
                {
                    "id": tc.get("id", ""),
                    "name": tc.get("function", {}).get("name", ""),
                    "arguments": tc.get("function", {}).get("arguments", "{}"),
                }
                for tc in raw_tool_calls
            ]
        return result

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        payload: Dict[str, Any] = {
            "model": self._resolve_model_id(model),
            "messages": messages_to_dicts(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **kwargs,
        }
        # Default to tool_choice=auto when tools are provided
        if "tools" in payload and "tool_choice" not in payload:
            payload["tool_choice"] = "auto"
        if answered_usage.get() is not None:
            payload.setdefault("stream_options", {"include_usage": True})
        url = f"{self._api_prefix}/chat/completions"
        try:
            # ASYNC streaming: ``httpx.AsyncClient`` + ``aiter_lines`` never
            # blocks the event loop between tokens (the previous SYNC
            # ``httpx.Client`` + ``iter_lines`` inside this ``async def`` blocked
            # the single uvicorn worker on every inter-token wait, serializing all
            # concurrent chats and letting one wedged read freeze the whole API).
            # The shared client keeps pooled connections across turns.
            client = self._get_async_client()
            async with contextlib.AsyncExitStack() as stack:
                resp = await _open_chat_stream(stack, client, url, payload, model)
                # ``not is_success`` covers 3xx as well as 4xx/5xx. With
                # ``follow_redirects`` off (the default) an unexpected redirect
                # would otherwise fall through to ``aiter_lines`` and surface as
                # a silent EMPTY stream instead of a clean engine error.
                if not resp.is_success:
                    # Load the (short) error body before touching ``.text``:
                    # a streaming response is otherwise unread.
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)
                detail = None
                frames = _StreamFrames()
                runaway = _Runaway()
                async for line in resp.aiter_lines():
                    detail = _queue_detail(line) or detail
                    ahead = _queued_ahead(line)
                    if ahead is not None:
                        yield QueueStatus(ahead, detail)
                        continue
                    chunk = frames.parse(line)
                    if chunk == "[DONE]":
                        break
                    if chunk is None:
                        continue
                    note_answered_model(model, chunk.get("model"))
                    note_answered_usage(chunk.get("usage"))
                    # The final chunk may carry ``"choices": []`` (usage-only
                    # chunk, as sent by OpenAI-style gateways).
                    choice = (chunk.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield content
                        if runaway.add(content):
                            yield RUNAWAY_NOTE
                            return
                frames.require_finish()
        except STREAM_TRANSPORT_ERRORS as exc:
            # A wedged upstream read trips ``timeout`` (ReadTimeout) and is mapped
            # here, so the request fails cleanly at the configured bound instead
            # of hanging indefinitely (see STREAM_TRANSPORT_ERRORS for why the
            # set is exactly this narrow).
            raise self._transport_error(exc) from exc

    async def stream_full(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator["StreamChunk"]:
        """Yield StreamChunks with content, tool_calls, and finish_reason."""
        msg_dicts = messages_to_dicts(messages)
        payload: Dict[str, Any] = {
            "model": self._resolve_model_id(model),
            "messages": msg_dicts,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **kwargs,
        }
        if "tools" in payload and "tool_choice" not in payload:
            payload["tool_choice"] = "auto"
        url = f"{self._api_prefix}/chat/completions"
        try:
            # ASYNC streaming (see ``stream``): non-blocking shared client so
            # rich streaming never stalls the event loop and honours ``timeout``.
            client = self._get_async_client()
            async with contextlib.AsyncExitStack() as stack:
                resp = await _open_chat_stream(stack, client, url, payload, model)
                # ``not is_success`` covers 3xx as well as 4xx/5xx. With
                # ``follow_redirects`` off (the default) an unexpected redirect
                # would otherwise fall through to ``aiter_lines`` and surface as
                # a silent EMPTY stream instead of a clean engine error.
                if not resp.is_success:
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)
                frames = _StreamFrames()
                runaway = _Runaway()
                async for line in resp.aiter_lines():
                    chunk = frames.parse(line)
                    if chunk == "[DONE]":
                        break
                    if chunk is None:
                        continue
                    # The final chunk may carry ``"choices": []`` with only
                    # ``usage``; keep the usage instead of raising IndexError.
                    choice = (chunk.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    finish = choice.get("finish_reason")
                    content = delta.get("content")
                    tool_calls = delta.get("tool_calls")
                    usage = chunk.get("usage")

                    if content or tool_calls or finish or usage:
                        yield StreamChunk(
                            content=content,
                            tool_calls=tool_calls,
                            finish_reason=finish,
                            usage=usage,
                        )
                    if runaway.add(content or ""):
                        yield StreamChunk(content=RUNAWAY_NOTE, finish_reason="stop")
                        return
                frames.require_finish()
        except STREAM_TRANSPORT_ERRORS as exc:
            # See ``stream``: transport failures (incl. a mid-stream server
            # disconnect) map to a clean error; the set is kept narrow so
            # cancellation still propagates.
            raise self._transport_error(exc) from exc

    def list_models(self) -> List[str]:
        try:
            resp = self._client.get(f"{self._api_prefix}/models")
            resp.raise_for_status()
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.HTTPStatusError,
        ) as exc:
            logger.warning(
                "Failed to list models from %s at %s: %s",
                self.engine_id,
                self._host,
                exc,
            )
            return []
        data = resp.json()
        rows = data.get("data", [])
        self._windows = {
            m["id"]: m["context_length"]
            for m in rows
            if isinstance(m.get("context_length"), int) and m["context_length"] > 0
        }
        # A row's own display name (the door's ``pronis_own.name``), so a stable
        # alias such as ``local`` can be shown as the model behind it.
        self._names = {
            m["id"]: own["name"]
            for m in rows
            if isinstance(own := m.get("pronis_own"), dict)
            and isinstance(own.get("name"), str)
            and own["name"].strip()
        }
        return [m["id"] for m in rows]

    def model_name(self, model: str) -> str | None:
        """Display name from the server's own list, listed again on a miss (the
        box may have changed model since the last listing)."""
        if model not in (getattr(self, "_names", None) or {}):
            self.list_models()
        return (getattr(self, "_names", None) or {}).get(model)

    def context_length(self, model: str) -> int | None:
        """The model's window from the server's own list (``context_length``,
        OpenRouter's field), listed again only for a model not seen with one."""
        windows = getattr(self, "_windows", {})
        if model not in windows:
            self.list_models()
            windows = getattr(self, "_windows", {})
        return windows.get(model)

    def health(self) -> bool:
        try:
            resp = self._client.get(f"{self._api_prefix}/models", timeout=2.0)
            return resp.status_code == 200
        except Exception as exc:
            logger.debug(
                "%s health check failed at %s: %s",
                self.engine_id,
                self._host,
                exc,
            )
            return False

    def close(self) -> None:
        self._client.close()
        self._close_async_client()


# ``EngineContextLengthError`` moved to ``openjarvis.engine._base``; re-exported
# here for callers/tests that import it from this module.
__all__ = ["_OpenAICompatibleEngine", "EngineContextLengthError"]
