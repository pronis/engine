"""Bridge sync agent.run() + EventBus events to an async SSE generator.

Subscribes to EventBus callbacks that push events into an asyncio.Queue,
runs agent.run() in a background thread, and yields SSE-formatted strings
from the queue for consumption by FastAPI's StreamingResponse.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from contextlib import contextmanager, nullcontext
from typing import Any, AsyncGenerator, Callable, Optional

import anyio
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from openjarvis.agents._stubs import AgentContext, BaseAgent
from openjarvis.core.events import Event, EventBus, EventType
from openjarvis.server.models import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    DeltaMessage,
    StreamChoice,
    UsageInfo,
)

# EventTypes we subscribe to and their corresponding SSE event names
_EVENT_MAP = {
    EventType.AGENT_TURN_START: "agent_turn_start",
    EventType.INFERENCE_START: "inference_start",
    EventType.INFERENCE_END: "inference_end",
    EventType.TOOL_CALL_START: "tool_call_start",
    EventType.TOOL_CALL_END: "tool_call_end",
    EventType.TOOL_CALL_PROGRESS: "tool_call_progress",
}

# Sentinel signalling that the agent thread has finished
_DONE = object()


def _estimate_prompt_tokens(messages: list) -> int:
    """Estimate prompt tokens from request messages (incl. system, user, context).

    Uses ~4 chars per token heuristic. Ensures system and all context are counted.
    """
    total = 0
    for m in messages:
        text = getattr(m, "content", None) or ""
        if isinstance(text, str):
            total += max(1, len(text) // 4)
        # Tool call messages may have structured content; still count what we can
        if hasattr(m, "tool_calls") and m.tool_calls:
            for tc in m.tool_calls:
                fn = tc.get("function") if isinstance(tc, dict) else {}
                args = fn.get("arguments", "") if isinstance(fn, dict) else ""
                total += max(1, len(str(args)) // 4)
    return total


@contextmanager
def request_budget(agent: Any, request: Any):
    """Run the turn on the request's ``max_tokens`` when it asks for more.

    The app sends its own budget (4096 by default); the agent's configured one is
    1024 unless the box raised it. A request never lowers it, since its own field
    defaults to 1024 when a client sets nothing. Call under the agent's model lock.
    """
    original = getattr(agent, "_max_tokens", None)
    asked = getattr(request, "max_tokens", None)
    if isinstance(original, int) and isinstance(asked, int) and asked > original:
        agent._max_tokens = asked
    try:
        yield
    finally:
        if isinstance(original, int):
            agent._max_tokens = original


class TalkStreamingResponse(StreamingResponse):
    """Watch for disconnect while an agent waits without sending any frames."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Starlette's ASGI 2.4 path only observes disconnect on the next send.
        # A Talk waiting for approval can be idle until its card times out.
        try:
            async with anyio.create_task_group() as tasks:
                async def watch() -> None:
                    await self.listen_for_disconnect(receive)
                    tasks.cancel_scope.cancel()

                tasks.start_soon(watch)
                try:
                    await self.stream_response(send)
                except OSError as exc:
                    raise ClientDisconnect() from exc
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            # A send can fail while our iterator is suspended at a yield.
            # Close that iterator too, so its worker's cancellation flag is set.
            if close := getattr(self.body_iterator, "aclose", None):
                with anyio.CancelScope(shield=True):
                    await close()
        if self.background is not None:
            await self.background()


class AgentStreamBridge:
    """Bridge between a synchronous agent and an async SSE stream.

    Pattern:
    1. Subscribe EventBus callbacks that push events into an asyncio.Queue
       via ``loop.call_soon_threadsafe()``.
    2. Run ``agent.run()`` in a thread via ``asyncio.to_thread()``.
    3. Async generator reads from queue and yields SSE-formatted strings.
    4. Unsubscribe from EventBus in ``finally`` block.
    """

    def __init__(
        self,
        agent: BaseAgent,
        bus: EventBus,
        model: str,
        request: ChatCompletionRequest,
        *,
        trace_store: Any = None,
        complexity_info: Any = None,
        model_lock: Any = None,
        on_complete: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Bridge one agent turn onto SSE.

        The keyword arguments carry the per-request extras the non-streaming
        route already provides, so a caller can swap this bridge in without
        losing them; all default to None, which is the bare bridge.

        Parameters
        ----------
        trace_store:
            When set, the run is wrapped in a ``TraceCollector`` so the turn
            records a trace, as ``routes._handle_agent`` does.
        complexity_info:
            Attached to the finish chunk under ``complexity``.
        model_lock:
            Held across the model override/run/restore cycle; ``agent.run()``
            reads ``_model`` throughout, so concurrent requests on one agent
            need it.
        on_complete:
            Called with the final content once the stream has emitted it
            (memory recording for the chat route).
        """
        self._agent = agent
        self._bus = bus
        self._model = model
        self._request = request
        self._trace_store = trace_store
        self._complexity_info = complexity_info
        self._model_lock = model_lock
        self._on_complete = on_complete
        self._chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        self._cancelled = threading.Event()
        self._queue: asyncio.Queue = asyncio.Queue()
        self._callbacks: dict[EventType, object] = {}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _make_callback(self, event_type: EventType):
        """Create a callback that pushes the event onto the async queue."""
        loop = asyncio.get_event_loop()

        def _cb(event: Event) -> None:
            loop.call_soon_threadsafe(self._queue.put_nowait, event)

        self._callbacks[event_type] = _cb
        return _cb

    def _subscribe_all(self) -> None:
        """Subscribe to all relevant EventBus event types."""
        for et in _EVENT_MAP:
            self._bus.subscribe(et, self._make_callback(et))

    def _unsubscribe_all(self) -> None:
        """Remove all registered subscriptions."""
        for et, cb in self._callbacks.items():
            self._bus.unsubscribe(et, cb)
        self._callbacks.clear()

    def _format_named_event(self, name: str, data: dict) -> str:
        """Format an SSE event with an explicit ``event:`` field."""
        if name == "tool_call_start" and not isinstance(data.get("arguments"), str):
            # The in-process event bus uses parsed arguments for trace/eval
            # consumers, while the web SSE contract expects their JSON text.
            # Copy before normalizing so other subscribers keep the object.
            data = dict(data)
            data["arguments"] = json.dumps(data.get("arguments"))
        return f"event: {name}\ndata: {json.dumps(data)}\n\n"

    def _run_agent(self) -> object:
        """Execute the agent synchronously (called via asyncio.to_thread)."""
        from openjarvis.security import model_egress
        from openjarvis.server.chat_taint import conversation_taint

        ctx = AgentContext()
        # Build conversation context from prior messages
        if len(self._request.messages) > 1:
            from openjarvis.core.types import Message, Role

            for m in self._request.messages[:-1]:
                role = Role(m.role) if m.role in {r.value for r in Role} else Role.USER
                ctx.conversation.add(
                    Message(
                        role=role,
                        content=m.content or "",
                        name=m.name,
                        tool_call_id=m.tool_call_id,
                        images=m.images or None,
                    )
                )

        input_text = (
            self._request.messages[-1].content if self._request.messages else ""
        )
        if self._request.messages and self._request.messages[-1].images:
            ctx.metadata["images"] = list(self._request.messages[-1].images)
        if self._request.use_tool:
            ctx.metadata["use_tool"] = self._request.use_tool

        # Override agent model for this request if the caller specified one
        with self._model_lock or nullcontext():
            original_model = self._agent._model
            if self._model:
                self._agent._model = self._model
            try:
                with (
                    conversation_taint(self._agent, self._request.messages),
                    request_budget(self._agent, self._request),
                    model_egress.turn(
                        getattr(self._agent, "_executor", None), fresh=True,
                        cancelled=self._cancelled,
                    ),
                ):
                    if self._trace_store is not None:
                        from openjarvis.traces.collector import TraceCollector

                        collector = TraceCollector(
                            self._agent,
                            store=self._trace_store,
                            bus=self._bus,
                        )
                        return collector.run(input_text, context=ctx)
                    return self._agent.run(input_text, context=ctx)
            finally:
                self._agent._model = original_model

    # ------------------------------------------------------------------
    # Public streaming interface
    # ------------------------------------------------------------------

    async def stream(self) -> AsyncGenerator[str, None]:
        """Async generator that yields SSE-formatted strings."""
        self._subscribe_all()

        # Kick off agent.run() in a background thread
        loop = asyncio.get_event_loop()
        agent_task = asyncio.ensure_future(asyncio.to_thread(self._run_agent))

        def _on_done(fut):
            loop.call_soon_threadsafe(self._queue.put_nowait, _DONE)

        agent_task.add_done_callback(_on_done)

        try:
            # Send initial role chunk (OpenAI-compatible)
            first_chunk = ChatCompletionChunk(
                id=self._chunk_id,
                model=self._model,
                choices=[
                    StreamChoice(
                        delta=DeltaMessage(role="assistant"),
                    )
                ],
            )
            yield f"data: {first_chunk.model_dump_json()}\n\n"

            # Drain queue until the agent finishes
            while True:
                item = await self._queue.get()

                if item is _DONE:
                    break

                if isinstance(item, Event):
                    sse_name = _EVENT_MAP.get(item.event_type)
                    if sse_name:
                        yield self._format_named_event(sse_name, item.data)

            # Agent is done -- retrieve result
            try:
                agent_result = agent_task.result()
            except Exception as exc:
                from openjarvis.server.routes import _error_frames

                for frame in _error_frames(self._chunk_id, self._model, exc):
                    yield frame
                return

            # Emit tool results metadata if any
            tool_results_data = []
            for tr in agent_result.tool_results:
                tool_results_data.append(
                    {
                        "tool_name": tr.tool_name,
                        "success": tr.success,
                        "output": tr.content,
                        "latency_ms": tr.latency_seconds * 1000,
                    }
                )

            if tool_results_data:
                yield self._format_named_event(
                    "tool_results",
                    {"results": tool_results_data},
                )

            # ``agent.run()`` already produced the authoritative, grounded
            # response.  Do not call the engine again here: a second inference
            # would not have the agent's system prompt, tool transcript, or
            # other internal context and could therefore contradict the
            # result reported by the agent events.  Replay the final content
            # in chunks so the OpenAI-compatible streaming response stays
            # consistent with the completed agent run.
            content = agent_result.content or ""
            if content:
                words = content.split(" ")
                for i, word in enumerate(words):
                    token = word if i == 0 else " " + word
                    chunk = ChatCompletionChunk(
                        id=self._chunk_id,
                        model=self._model,
                        choices=[
                            StreamChoice(
                                delta=DeltaMessage(content=token),
                            )
                        ],
                    )
                    yield f"data: {chunk.model_dump_json()}\n\n"
                    await asyncio.sleep(0.012)

            # Final chunk: finish_reason + usage
            prompt_tokens = agent_result.metadata.get("prompt_tokens", 0)
            completion_tokens = agent_result.metadata.get(
                "completion_tokens",
                0,
            )
            total_tokens = agent_result.metadata.get("total_tokens", 0)
            estimated = total_tokens == 0
            if estimated:
                # Fallback: estimate from request messages (incl. system) + content
                completion_tokens = max(len(content) // 4, 1)
                prompt_tokens = _estimate_prompt_tokens(self._request.messages)
                total_tokens = prompt_tokens + completion_tokens

            final_chunk = ChatCompletionChunk(
                id=self._chunk_id,
                model=self._model,
                choices=[
                    StreamChoice(
                        delta=DeltaMessage(),
                        finish_reason="stop",
                    )
                ],
            )
            final_data = json.loads(final_chunk.model_dump_json())
            final_data["usage"] = UsageInfo(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            ).model_dump()
            if estimated:
                final_data["usage"]["estimated"] = True
            if self._complexity_info is not None:
                final_data["complexity"] = self._complexity_info.model_dump()
            yield f"data: {json.dumps(final_data)}\n\n"

            if self._on_complete is not None:
                self._on_complete(content)

            yield "data: [DONE]\n\n"

        finally:
            # Cancelling to_thread does not stop its worker. Revoke consent
            # before cancelling the awaiter, including on generator close.
            self._cancelled.set()
            if not agent_task.done():
                agent_task.cancel()
            self._unsubscribe_all()


async def create_agent_stream(
    agent: BaseAgent,
    bus: EventBus,
    model: str,
    request: ChatCompletionRequest,
    *,
    trace_store: Any = None,
    complexity_info: Any = None,
    model_lock: Any = None,
    on_complete: Optional[Callable[[str], None]] = None,
) -> StreamingResponse:
    """Create an AgentStreamBridge and return a FastAPI StreamingResponse.

    Keyword arguments are passed straight to :class:`AgentStreamBridge`.
    """
    bridge = AgentStreamBridge(
        agent,
        bus,
        model,
        request,
        trace_store=trace_store,
        complexity_info=complexity_info,
        model_lock=model_lock,
        on_complete=on_complete,
    )
    return TalkStreamingResponse(
        bridge.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


__all__ = ["AgentStreamBridge", "create_agent_stream"]
