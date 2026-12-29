"""Route handlers for the OpenAI-compatible API server."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import threading
import traceback
import uuid
import weakref
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from openjarvis.agents import turn_stop
from openjarvis.core.paths import get_config_dir
from openjarvis.core.types import Message, Role, ToolCall
from openjarvis.engine._stubs import (
    QueueStatus,
    answered_model,
    answered_usage,
    queue_listener,
    token_listener,
)
from openjarvis.security import talk_scope
from openjarvis.server import chat_pictures
from openjarvis.server.model_capabilities import is_embed_only_model
from openjarvis.server.models import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    Choice,
    ChoiceMessage,
    ComplexityInfo,
    DeltaMessage,
    ModelListResponse,
    ModelObject,
    StreamChoice,
    UsageInfo,
)
from openjarvis.server.stream_bridge import TalkStreamingResponse

router = APIRouter()


def _to_messages(chat_messages) -> list[Message]:
    """Convert Pydantic ChatMessage objects to core Message objects."""
    messages = []
    for m in chat_messages:
        role = Role(m.role) if m.role in {r.value for r in Role} else Role.USER
        messages.append(
            Message(
                role=role,
                content=m.content or "",
                name=m.name,
                tool_calls=[
                    ToolCall(
                        id=tool_call.get("id", ""),
                        name=tool_call.get("function", {}).get("name", ""),
                        arguments=tool_call.get("function", {}).get("arguments", "{}"),
                    )
                    for tool_call in (m.tool_calls or [])
                ]
                or None,
                tool_call_id=m.tool_call_id,
                images=m.images or None,
                metadata=(
                    {"openjarvis_identity_prompt": True}
                    if getattr(m, "_identity_prompt", False) is True
                    else {}
                ),
            )
        )
    return messages


def _ensure_identity_prompt(messages: list[Message], app_config) -> list[Message]:
    """Return one leading system message, adding identity when needed.

    The desktop UI's chat backend posts only user/assistant turns to
    ``/v1/chat/completions`` (see ``frontend/.../Chat/InputArea.tsx``), so
    nothing grounds the model's identity. Without a system prompt the model
    answers from its training identity (e.g. "I'm Claude", "I am Qwen"),
    which is what #540 reported. The CLI paths inject this via
    ``SystemPromptBuilder`` / ``BaseAgent``; the engine-direct server paths
    did not. This mirrors the agent fallback in ``agents/_stubs.py``.

    If any caller-supplied message already carries a system role, the caller
    has supplied their own grounding and we do not add the server identity.
    All system messages are still folded into one leading entry because some
    chat templates reject multiple or mid-history system roles. Internally
    tagged memory context does not count as caller grounding.

    Resolution of the identity text: the config comes from ``app.state`` when
    wired, otherwise ``load_config()``; the prompt itself is assembled by
    ``SystemPromptBuilder`` from ``agent.default_system_prompt`` plus the
    persona files (SOUL.md/MEMORY.md/USER.md), matching
    ``_build_managed_system_prompt`` in ``agent_manager_routes.py``. Config
    resolution is wrapped so a broken/missing config degrades to "no
    injection" rather than crashing the endpoint, but the failure is logged
    (per REVIEW.md — never silently swallow).
    """

    def _is_caller_system_prompt(m: Message) -> bool:
        return m.role == Role.SYSTEM and not m.metadata.get("memory_context")

    system_messages = [message for message in messages if message.role == Role.SYSTEM]
    caller_supplied_system = any(
        _is_caller_system_prompt(message) for message in system_messages
    )
    identity_already_applied = any(
        message.metadata.get("openjarvis_identity_prompt")
        for message in system_messages
    )

    prompt = ""
    if not caller_supplied_system and not identity_already_applied:
        try:
            cfg = app_config
            if cfg is None:
                from openjarvis.core.config import load_config

                cfg = load_config()

            from openjarvis.prompt.builder import SystemPromptBuilder

            builder = SystemPromptBuilder(
                agent_template=cfg.agent.default_system_prompt or "",
                memory_files_config=getattr(cfg, "memory_files", None),
                system_prompt_config=getattr(cfg, "system_prompt", None),
            )
            prompt = builder.build()
        except Exception:
            logging.getLogger("openjarvis.server").debug(
                "Identity system prompt resolution failed; "
                "serving request without identity grounding",
                exc_info=True,
            )

    system_parts = []
    if prompt:
        system_parts.append(prompt)
    system_parts.extend(message.text for message in system_messages if message.text)
    non_system_messages = [
        message for message in messages if message.role != Role.SYSTEM
    ]

    if not system_parts:
        return non_system_messages

    if system_messages:
        first_system = system_messages[0]
        metadata = dict(first_system.metadata)
        if prompt:
            # Preserve the first system message's metadata while tagging the
            # server-built identity so BaseAgent does not build it a second
            # time if this normalized conversation later reaches agent code.
            metadata["openjarvis_identity_prompt"] = True
        combined_system = replace(
            first_system,
            content="\n\n".join(system_parts),
            metadata=metadata,
        )
    else:
        combined_system = Message(
            role=Role.SYSTEM,
            content=prompt,
            metadata={"openjarvis_identity_prompt": True},
        )

    return [combined_system, *non_system_messages]


def _stamp_latest_user(messages: list[Message], app_config) -> list[Message]:
    """Append the user's local minute to their latest message for the model.

    The server identity names the date only, so a local model's cached prefix
    holds all day (chat templates put the tools after the system message).
    Only the model's copy is stamped: the request, its trace and the stored
    exchange keep the user's words.
    """
    if not (
        messages
        and messages[0].role == Role.SYSTEM
        and messages[0].metadata.get("openjarvis_identity_prompt")
    ):
        return messages
    try:
        cfg = app_config
        if cfg is None:
            from openjarvis.core.config import load_config

            cfg = load_config()
        from openjarvis.prompt.time_context import time_note_for

        note = time_note_for(getattr(cfg, "system_prompt", None))
    except Exception:
        logging.getLogger("openjarvis.server").debug(
            "Time note resolution failed; sending the message unstamped",
            exc_info=True,
        )
        return messages
    if not note:
        return messages
    for index in range(len(messages) - 1, 0, -1):
        last = messages[index]
        if last.role == Role.USER and isinstance(last.content, str):
            stamped = list(messages)
            stamped[index] = replace(last, content=f"{last.content}\n\n{note}")
            return stamped
    return messages


@router.post("/v1/chat/stop")
async def chat_stop(request_body: dict, request: Request):
    """Stop a running turn; only a principal that writes memory holds a real turn."""
    security = getattr(getattr(request.app.state, "config", None), "security", None)
    writers = getattr(security, "memory_write_principals", None)
    if writers and getattr(request.state, "principal", None) not in writers:
        raise HTTPException(status_code=403, detail="not yours to stop")
    return {"stopped": turn_stop.stop(str(request_body.get("turn", "")))}


@router.post("/v1/chat/completions")
async def chat_completions(request_body: ChatCompletionRequest, request: Request):
    """Handle chat completion requests (streaming and non-streaming)."""
    engine = request.app.state.engine
    agent = getattr(request.app.state, "agent", None)
    model = request_body.model
    use_server_agent = (
        agent is not None
        and not request_body.tools
        and (not request_body.stream or bool(getattr(agent, "_tools", None)))
    )

    config = getattr(request.app.state, "config", None)
    # Set for this request's task; asyncio.to_thread and the tool runner carry
    # it to the agent and its tools.
    from openjarvis.memory.service import admit_memory_writes

    admit_memory_writes(request)
    turn_id = request.headers.get(turn_stop.HEADER) or None
    if turn_id:
        turn_stop.begin(turn_id)
    talk_scope.begin_tools_off(
        ",".join(
            request.headers.get(name, "")
            for name in (talk_scope.TOOLS_OFF_HEADER, talk_scope.OLD_TOOLS_OFF_HEADER)
        )
    )
    # A talk keys this conversation's taint and the owner's per-talk grant, so only
    # the cockpit's own principals may name one; anyone else is an unnamed conversation.
    security = getattr(config, "security", None)
    writers = getattr(security, "memory_write_principals", None)
    if writers and getattr(request.state, "principal", None) in writers:
        talk_scope.begin(
            request.headers.get(talk_scope.HEADER, ""),
            "1" in (
                request.headers.get(talk_scope.SECRET_HEADER),
                request.headers.get(talk_scope.OLD_SECRET_HEADER),
            ),
        )

    # video_generate may start from a picture of any message in this chat.
    chat_pictures.PICTURES.set(chat_pictures.of_messages(request_body.messages))

    # Inject memory context into messages before dispatching
    memory_backend = getattr(request.app.state, "memory_backend", None)
    if (
        config is not None
        and config.agent.context_from_memory
        and request_body.messages
    ):
        try:
            from openjarvis.tools.storage.context import ContextConfig, inject_context

            memory_service = getattr(request.app.state, "memory_service", None)
            facts = memory_service.list_facts() if memory_service is not None else []

            # Extract query from the last user message
            query_text = ""
            for m in reversed(request_body.messages):
                if m.role == "user" and m.content:
                    query_text = m.content
                    break

            if query_text:
                messages = _to_messages(request_body.messages)
                # Direct engine paths need the server identity folded into
                # memory here so adapters receive one leading system message.
                # Agent paths build that same identity in BaseAgent; injecting
                # it at both layers duplicates the prompt around memory.
                if not use_server_agent:
                    messages = _ensure_identity_prompt(messages, config)
                ctx_cfg = ContextConfig(
                    top_k=config.memory.context_top_k,
                    min_score=config.memory.context_min_score,
                    max_context_tokens=config.memory.context_max_tokens,
                    in_turn=config.memory.context_in_turn,
                )
                enriched = inject_context(
                    query_text,
                    messages,
                    memory_backend,
                    config=ctx_cfg,
                    facts=facts,
                )
                # Rebuild after identity/context merging so downstream engine
                # adapters always receive exactly one system message.
                from openjarvis.server.models import ChatMessage

                new_msgs = []
                for msg in enriched:
                    new_msgs.append(
                        ChatMessage(
                            role=msg.role.value,
                            content=msg.content,
                            name=msg.name,
                            tool_calls=[
                                {
                                    "id": tool_call.id,
                                    "type": "function",
                                    "function": {
                                        "name": tool_call.name,
                                        "arguments": tool_call.arguments,
                                    },
                                }
                                for tool_call in (msg.tool_calls or [])
                            ]
                            or None,
                            tool_call_id=getattr(msg, "tool_call_id", None),
                            images=msg.images,
                        )
                    )
                # Marked out of band, so a caller cannot claim the mark; chat
                # taint keys a conversation on its first user message, never this.
                for msg, chat_msg in zip(enriched, new_msgs):
                    if msg.role == Role.USER and msg.metadata.get("memory_context"):
                        chat_msg._memory_context = True
                    if msg.role == Role.SYSTEM and msg.metadata.get(
                        "openjarvis_identity_prompt"
                    ):
                        chat_msg._identity_prompt = True
                request_body.messages = new_msgs
        except Exception:
            logging.getLogger("openjarvis.server").debug(
                "Memory context injection failed",
                exc_info=True,
            )

    # Long pasted text: fenced as material, read section by section when over
    # the window (server/long_input.py). Raw function-calling clients skip it.
    agent_cfg = getattr(config, "agent", None)
    if (
        (
            getattr(agent_cfg, "long_input_tokens", 0) > 0
            or getattr(agent_cfg, "long_output_tokens", 0) > 0
        )
        and not request_body.tools
        and request_body.messages
    ):
        from openjarvis.server import long_input, long_output

        def _ask(system: str, user: str, max_tokens: int) -> str:
            result = engine.generate(
                [
                    Message(role=Role.SYSTEM, content=system),
                    Message(role=Role.USER, content=user),
                ],
                model=model,
                max_tokens=max_tokens,
                temperature=0.2,
            )
            return result.get("content") or ""

        long_messages = [
            {"role": m.role, "content": m.content} for m in request_body.messages
        ]
        # What the model holds, asked only for a message long enough to matter.
        last_text = next(
            (m["content"] for m in reversed(long_messages) if m["role"] == "user"), ""
        )
        window = (
            await asyncio.to_thread(
                getattr(engine, "context_length", lambda _model: None), model
            )
            if isinstance(last_text, str) and len(last_text) >= long_input.FENCE_MIN
            else None
        )
        sizing = dict(
            window=window, share=getattr(agent_cfg, "long_input_window_share", 0.0)
        )
        # Before the reading replaces old documents by notes: read_document
        # gives the model their full text again.
        # Listed only when the agent has the tool, so no note points to it in vain.
        rereadable = use_server_agent and any(
            getattr(t, "tool_id", None) == "read_document"
            for t in getattr(agent, "_tools", None) or []
        )
        long_input.ATTACHED.set(
            (
                long_input.attached(long_messages) if rereadable else [],
                agent_cfg.long_input_chunk_tokens,
            )
        )

        # A stated length above the setting is written in sections (long_output).
        asked = next(
            (m["content"] for m in reversed(long_messages) if m["role"] == "user"), ""
        )
        stated = long_output.wants(
            long_input.split(asked or "")[0],
            getattr(agent_cfg, "long_output_tokens", 0),
        )

        def _write_args() -> dict:
            brief = next(
                m.content for m in reversed(request_body.messages) if m.role == "user"
            )
            return dict(
                brief=brief,
                ask=_ask,
                stated=stated,
                section_tokens=agent_cfg.long_output_section_tokens,
                max_sections=agent_cfg.long_output_max_sections,
            )

        async def _write_long() -> str:
            try:
                return await asyncio.to_thread(
                    lambda: long_output.write(**_write_args())
                )
            except Exception as exc:
                logging.getLogger("openjarvis.server").error(
                    "Writing the long piece failed", exc_info=True
                )
                raise HTTPException(
                    status_code=502, detail=f"Writing the long piece failed: {exc}"
                ) from exc

        async def _stream_long_output():
            """status frame per step, then each section as it is written."""
            chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
            started = False
            steps = long_output.steps(**_write_args())
            while True:
                try:
                    step = await asyncio.to_thread(next, steps, None)
                except Exception as exc:
                    logging.getLogger("openjarvis.server").error(
                        "Writing the long piece failed", exc_info=True
                    )
                    yield _sse_event(
                        "error", {"message": f"Writing the long piece failed: {exc}"}
                    )
                    yield "data: [DONE]\n\n"
                    return
                if step is None:
                    break
                kind, value = step
                if kind == "status":
                    yield _sse_event("status", {"message": value})
                    continue
                if not started:
                    started = True
                    yield _chunk_frame(
                        chunk_id, model, DeltaMessage(role="assistant"), None
                    )
                yield _chunk_frame(chunk_id, model, DeltaMessage(content=value), None)
            yield _chunk_frame(chunk_id, model, DeltaMessage(), "stop")
            yield "data: [DONE]\n\n"

        async def _read_long() -> str | None:
            """Read the long text; a transform's finished answer, else None."""
            try:
                prepared = await asyncio.to_thread(
                    long_input.prepare,
                    long_messages,
                    _ask,
                    long_tokens=agent_cfg.long_input_tokens,
                    chunk_tokens=agent_cfg.long_input_chunk_tokens,
                    **sizing,
                )
            except Exception as exc:
                logging.getLogger("openjarvis.server").error(
                    "Reading long text failed", exc_info=True
                )
                raise HTTPException(
                    status_code=502, detail=f"Reading the long text failed: {exc}"
                ) from exc
            request_body.messages = [
                m.model_copy(update={"content": p["content"]})
                for m, p in zip(request_body.messages, prepared.messages)
            ]
            return prepared.final

        reads = long_input.reads_in_sections(
            long_messages,
            long_tokens=agent_cfg.long_input_tokens,
            chunk_tokens=agent_cfg.long_input_chunk_tokens,
            **sizing,
        )
        if request_body.stream and (reads or stated):
            # Reading takes minutes: answer the request now with a status frame
            # (a named event, never answer content), then stream what follows.
            async def _stream_after_reading():
                if reads:
                    yield _sse_event("status", {"message": READING_STATUS})
                try:
                    final = await _read_long()
                    if final is None and stated:
                        async for frame in _stream_long_output():
                            yield frame
                        return
                    response = (
                        _final_text_response(model, final, True)
                        if final is not None
                        else await _answer(
                            request,
                            request_body,
                            engine,
                            agent,
                            model,
                            use_server_agent,
                            config,
                        )
                    )
                except HTTPException as exc:
                    yield _sse_event("error", {"message": exc.detail})
                    yield "data: [DONE]\n\n"
                    return
                assert isinstance(response, StreamingResponse)
                try:
                    async for chunk in response.body_iterator:
                        yield chunk
                finally:
                    if close := getattr(response.body_iterator, "aclose", None):
                        await close()

            return TalkStreamingResponse(
                _stream_after_reading(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
            )
        final = await _read_long()
        if final is None and stated:
            final = await _write_long()
        if final is not None:
            return _final_text_response(model, final, request_body.stream)

    return await _answer(
        request, request_body, engine, agent, model, use_server_agent, config
    )


#: Sent as a status event while a long pasted text is read, until the first token.
READING_STATUS = "Reading the document section by section…"


def queue_message(ahead: int) -> str:
    """What the chat says while the shared model's queue holds the request."""
    return "Waiting for the shared model — " + (
        f"{ahead} ahead" if ahead else "next"
    )


def queue_event(status: QueueStatus) -> dict:
    """The status event's data: the English line for older apps, the detail for new."""
    d = status.detail
    queue = {"ahead": status.ahead}
    if d:
        queue["owner_requests"] = int(d.get("owner_requests") or 0)
        queue["friend_answered"] = bool(d.get("friend_answered"))
        queue["friends_ahead"] = int(d.get("friends_ahead") or 0)
    return {"message": queue_message(status.ahead), "queue": queue}


def _sse_event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


async def _answer(
    request, request_body, engine, agent, model, use_server_agent, config
):
    """The answer to a chat request whose messages are final."""
    # Run complexity analysis on the last user message
    complexity_info = None
    query_text_for_complexity = ""
    for m in reversed(request_body.messages):
        if m.role == "user" and m.content:
            query_text_for_complexity = m.content
            break
    if query_text_for_complexity:
        try:
            from openjarvis.learning.routing.complexity import (
                adjust_tokens_for_model,
                score_complexity,
            )

            cr = score_complexity(query_text_for_complexity)
            suggested = adjust_tokens_for_model(
                cr.suggested_max_tokens,
                model,
            )
            complexity_info = ComplexityInfo(
                score=cr.score,
                tier=cr.tier,
                suggested_max_tokens=suggested,
            )
            # Bump max_tokens when complexity suggests more than what
            # the client requested — never reduce below the request value.
            if suggested > request_body.max_tokens:
                request_body.max_tokens = suggested
        except Exception:
            logging.getLogger("openjarvis.server").debug(
                "Complexity analysis failed",
                exc_info=True,
            )

    if request_body.stream:
        # When the client passes `tools`, stream the model's raw
        # OpenAI-compat function-calling decision directly from the engine
        # (bypassing the agent) — the streaming mirror of the non-streaming
        # #454 fix. Routing client-supplied tools through a server-side agent
        # would execute the agent's different tool set and drop the raw tool
        # call the caller expects (#414).
        #
        # Without client-supplied tools, keep streaming requests on the
        # configured server agent so its server-side tool loop is available
        # to the desktop UI and other stream:true clients (#735). Fall back to
        # direct token streaming when no tool-bearing agent is configured.
        if request_body.tools:
            return await _handle_stream_tools(
                engine,
                model,
                request_body,
                complexity_info,
                app_config=config,
                bus=getattr(request.app.state, "bus", None),
                memory_service=getattr(request.app.state, "memory_service", None),
            )
        if use_server_agent:
            return await _handle_agent_stream(
                agent,
                model,
                request_body,
                complexity_info,
                trace_store=getattr(request.app.state, "trace_store", None),
                bus=getattr(request.app.state, "bus", None),
                memory_service=getattr(request.app.state, "memory_service", None),
                app_config=config,
                engine=engine,
            )
        return await _handle_stream(
            engine,
            model,
            request_body,
            complexity_info,
            trace_store=getattr(request.app.state, "trace_store", None),
            app_config=config,
            bus=getattr(request.app.state, "bus", None),
            memory_service=getattr(request.app.state, "memory_service", None),
        )

    # Non-streaming: use agent if available, otherwise direct engine call.
    #
    # EXCEPTION: when the client explicitly passed `tools`, they're asking
    # for raw OpenAI-compat function-calling — return the model's
    # tool_call decision verbatim. Routing through `_handle_agent` would
    # call `agent.run(input_text)`, which IGNORES `request_body.tools`,
    # runs the agent's own internal tool loop with its own (different)
    # tool spec, and returns only `result.content` — so the model's
    # tool_calls vanish and the user sees a generic acknowledgement
    # (e.g. "Understood. If you have another request...") that the
    # agent's re-prompted LLM produced. See #414.
    #
    # If a future caller needs agent orchestration WITH client-supplied
    # tools (e.g. injecting MCP tools through this endpoint and wanting
    # the agent to execute them), add an explicit opt-in header rather
    # than removing this guard — silent re-routing is what produced #414.
    # ``_handle_agent`` (sync ``agent.run()``) and ``_handle_direct`` (sync
    # ``engine.generate()``) both make blocking upstream calls; run them in a
    # worker thread so a slow/wedged non-streaming request can't stall the
    # event loop and every other concurrent request with it.
    cancelled = threading.Event()
    disconnect = None
    try:
        if use_server_agent:
            async def watch_disconnect() -> None:
                # The request body has already been read by FastAPI.
                while (await request.receive())["type"] != "http.disconnect":
                    pass
                cancelled.set()

            disconnect = asyncio.create_task(watch_disconnect())
            response = await asyncio.to_thread(
                _handle_agent,
                agent,
                model,
                request_body,
                complexity_info,
                trace_store=getattr(request.app.state, "trace_store", None),
                bus=getattr(request.app.state, "bus", None),
                cancelled=cancelled,
            )
        else:
            bus = getattr(request.app.state, "bus", None)
            response = await asyncio.to_thread(
                _handle_direct,
                engine,
                model,
                request_body,
                bus=bus,
                complexity_info=complexity_info,
                app_config=config,
            )
    except Exception as exc:
        error = _model_consent_failure(exc)
        if error is None:
            raise
        return JSONResponse({"error": error}, status_code=409)
    finally:
        cancelled.set()
        if disconnect is not None:
            disconnect.cancel()
            await asyncio.gather(disconnect, return_exceptions=True)

    # Hand the completed exchange to the background memory service.
    _remember_exchange(
        getattr(request.app.state, "memory_service", None),
        query_text_for_complexity,
        response,
        bus=getattr(request.app.state, "bus", None),
        source="server.chat",
    )
    return response


def _chunk_frame(chunk_id: str, model: str, delta, reason) -> str:
    chunk = ChatCompletionChunk(
        id=chunk_id,
        model=model,
        choices=[StreamChoice(delta=delta, finish_reason=reason)],
    )
    return f"data: {chunk.model_dump_json()}\n\n"


def _trace_without_text(exc: BaseException | None) -> str:
    """Where each exception in the chain was raised, without its message: a message
    can hold the upstream body or the prompt."""
    parts: list[str] = []
    while exc is not None and len(parts) < 10:
        where = "".join(traceback.format_tb(exc.__traceback__))
        parts.append(f"{type(exc).__name__}\n{where}")
        exc = exc.__cause__ or exc.__context__
    return "caused by ".join(parts)


def _model_consent_failure(exc: BaseException | None) -> dict | None:
    from openjarvis.engine._base import ModelConsentError

    for _ in range(10):
        if exc is None:
            break
        if isinstance(exc, ModelConsentError):
            return {"code": exc.code, "status": None, "message": str(exc)}
        exc = exc.__cause__ or exc.__context__
    return None


def _error_frames(chunk_id: str, model: str, exc: Exception):
    """An error for aware clients, then one readable chunk for older ones."""
    from openjarvis.engine._base import (
        EngineConnectionError,
        looks_like_context_length_error,
    )

    if error := _model_consent_failure(exc):
        yield f"data: {json.dumps({'error': error})}\n\n"
        yield _chunk_frame(
            chunk_id, model, DeltaMessage(content=error["message"]), "stop",
        )
        yield "data: [DONE]\n\n"
        return

    # Agent wrappers can hide the status. Never serialize the exception chain:
    # it contains the upstream URL, response body and sometimes the prompt.
    cause: BaseException | None = exc
    code, status = "", None
    for _ in range(10):
        if cause is None:
            break
        if isinstance(cause, EngineConnectionError):
            code, status = cause.code, cause.status
            if code or status or getattr(cause, "is_context_length_error", False):
                break
        cause = cause.__cause__ or cause.__context__

    # Any slug passes, so each refusal a door adds (daily_cap, rate_limited,
    # box_busy) reaches the app, which words it; anything else may be a body
    # fragment and is never echoed.
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", code or ""):
        code = "http_error" if status else "inference_error"
    if getattr(cause, "is_context_length_error", False) or (
        status in (None, 400) and looks_like_context_length_error(str(exc))
    ):
        code = "context_length_exceeded"
    message = {
        "context_length_exceeded": (
            "The input is too long. Please try a shorter message."
        ),
        "read_timeout": "The request timed out waiting for the model to respond.",
        "incomplete_response": "The model stream ended before the reply was complete.",
        "unreachable": "The model service could not be reached.",
        "remote_unreachable": "The shared computer could not be reached.",
        "queue_timeout": "The shared model stayed busy too long. Try again later.",
    }.get(code, "Sorry, an error occurred" + (f" (HTTP {status})." if status else "."))
    logging.getLogger("openjarvis.server").error(
        "Chat stream failed (%s, HTTP %s): %s", code, status, _trace_without_text(exc)
    )
    error = {"code": code, "status": status, "message": message}
    yield f"data: {json.dumps({'error': error})}\n\n"
    yield _chunk_frame(chunk_id, model, DeltaMessage(content=message), "stop")
    yield "data: [DONE]\n\n"


def _final_text_response(model: str, text: str, stream: bool):
    """A finished answer in the shapes the route already returns."""
    if not stream:
        return ChatCompletionResponse(
            model=model,
            choices=[Choice(message=ChoiceMessage(content=text))],
        )
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"

    async def generate():
        for delta, reason in (
            (DeltaMessage(role="assistant"), None),
            (DeltaMessage(content=text), None),
            (DeltaMessage(), "stop"),
        ):
            yield _chunk_frame(chunk_id, model, delta, reason)
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


def _response_content(response) -> str:
    """Extract assistant text from an OpenAI-compatible response object."""
    content = ""
    choices = getattr(response, "choices", None)
    if choices:
        content = getattr(choices[0].message, "content", "") or ""
    return content


def _record_completed_exchange(
    memory_service,
    user_text: str,
    assistant_text: str,
    *,
    bus=None,
    source: str = "server.chat",
) -> None:
    """Publish or submit a completed exchange without blocking a reply."""
    if not user_text:
        return
    from openjarvis.memory.service import MEMORY_WRITES

    if not MEMORY_WRITES.get() or turn_stop.stopped():
        return
    try:
        if bus is not None:
            from openjarvis.memory import publish_completed_exchange

            publish_completed_exchange(
                bus,
                user_text,
                assistant_text,
                source=source,
            )
        elif memory_service is not None:
            memory_service.submit(user_text, assistant_text)
    except Exception:  # noqa: BLE001 — memory is best-effort, never fail a reply
        logging.getLogger("openjarvis.server").debug(
            "Memory submit failed",
            exc_info=True,
        )


def _remember_exchange(
    memory_service,
    user_text: str,
    response,
    *,
    bus=None,
    source: str = "server.chat",
) -> None:
    """Record a completed non-streaming exchange."""
    _record_completed_exchange(
        memory_service,
        user_text,
        _response_content(response),
        bus=bus,
        source=source,
    )


def _ollama_model_host(engine: Any, *, model_name: str | None = None) -> str | None:
    """Resolve the configured Ollama host, respecting known ownership on delete."""
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    visited: set[int] = set()

    def _walk(current: Any) -> Iterator[str]:
        if current is None or id(current) in visited:
            return
        visited.add(id(current))

        if isinstance(current, InstrumentedEngine):
            yield from _walk(current._inner)
        elif isinstance(current, GuardrailsEngine):
            yield from _walk(current._engine)
        elif isinstance(current, MultiEngine):
            if model_name is not None:
                # Use the same ownership as inference without refreshing
                # other engines on the async model-management route.
                owner = current._model_map.get(model_name)
                if owner is not None:
                    yield from _walk(owner)
                    return
            for _, sub_engine in current._engines:
                yield from _walk(sub_engine)
        elif getattr(current, "engine_id", "") == "ollama":
            host = getattr(current, "_host", None)
            if isinstance(host, str) and host.strip():
                yield host

    hosts = _walk(engine)
    host = next(hosts, None)
    # Pulls still use the first configured Ollama. A delete without a
    # cached owner must never guess between distinct Ollama hosts.
    if model_name is not None and any(other != host for other in hosts):
        return None
    return host


def _engine_key_for_model(engine: Any, model: str) -> str | None:
    """Resolve the engine that advertised *model* through wrapper layers."""
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    current = engine
    while current is not None:
        if isinstance(current, MultiEngine):
            return current.engine_key_for(model)
        if isinstance(current, InstrumentedEngine):
            current = current._inner
            continue
        if isinstance(current, GuardrailsEngine):
            current = current._engine
            continue
        engine_id = getattr(current, "engine_id", None)
        return engine_id if isinstance(engine_id, str) else None
    return None


def _telemetry_engine(engine: Any, model: str, use_cloud: bool) -> str:
    """The engine label a finish chunk carries for the desktop's footer."""
    if use_cloud:
        return "cloud"
    return _engine_key_for_model(engine, model) or "ollama"


async def _telemetry_model_name(
    engine: Any, model: str, answered: list[str] | None = None
) -> dict[str, str]:
    """``model_name`` for the finish chunk: the model the response named, else
    the one the backend lists for *model*, else nothing."""
    if answered:
        return {"model_name": answered[0]}
    try:
        name = await asyncio.to_thread(engine.model_name, model)
    except Exception:  # a naming failure must never break a finished answer
        return {}
    return {"model_name": name} if isinstance(name, str) and name else {}


def _display_name(engine: Any, model: str) -> str | None:
    """The backend's display name for *model*; a naming failure never breaks a list."""
    try:
        name = engine.model_name(model)
    except Exception:
        return None
    return name if isinstance(name, str) and name else None


def _local_engine_advertises(
    engine: Any, model: str, *, known_models: set[str] | None = None
) -> bool:
    """Whether a non-cloud engine behind *engine* lists *model* verbatim.

    Local OpenAI-compatible servers such as LM Studio advertise
    ``publisher/model`` IDs (e.g. ``qwen/qwen3-4b-2507``) that look like
    OpenRouter IDs to :func:`~openjarvis.server.cloud_router.is_cloud_model`.
    When a local engine lists the exact ID, it owns the model.
    """
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    current = engine
    mapped_owner = False
    while True:
        if isinstance(current, InstrumentedEngine):
            current = current._inner
        elif isinstance(current, GuardrailsEngine):
            current = current._engine
        elif isinstance(current, MultiEngine):
            key = current.engine_key_for(model)
            current = next((eng for k, eng in current._engines if k == key), None)
            if current is None:
                return False
            mapped_owner = True
        else:
            break
    if getattr(current, "is_cloud", False) is True:
        return False
    if mapped_owner:
        return True
    if known_models is not None:
        return model in known_models
    try:
        return model in current.list_models()
    except Exception:
        logging.getLogger("openjarvis.server").debug(
            "Local model discovery failed; keeping ambiguous provider IDs local"
        )
        return "/" in model


def _uses_direct_cloud_router(engine: Any, model: str) -> bool:
    """Whether *model* should bypass the configured engine for direct cloud."""
    from openjarvis.server.cloud_router import get_provider, is_cloud_model

    if not is_cloud_model(model):
        return False
    engine_key = _engine_key_for_model(engine, model)
    if engine_key == "litellm":
        return False
    if engine_key == "nim":
        # Bare org/model IDs belong to the configured NIM backend. Explicit
        # cloud-provider namespaces and native cloud IDs retain their route.
        # Do not make a blocking model-list HTTP request on every chat turn.
        provider = get_provider(model)
        return "/" not in model or model.startswith(f"{provider}/")
    provider = get_provider(model)
    if model.startswith(f"{provider}/"):
        return True
    return not _local_engine_advertises(engine, model)


def _handle_direct(
    engine,
    model: str,
    req: ChatCompletionRequest,
    bus=None,
    complexity_info=None,
    app_config=None,
) -> ChatCompletionResponse:
    """Direct engine call without agent."""
    messages = _to_messages(req.messages)
    messages = _stamp_latest_user(
        _ensure_identity_prompt(messages, app_config), app_config
    )
    kwargs: dict[str, Any] = {}
    if req.tools:
        kwargs["tools"] = req.tools
    if bus:
        from openjarvis.telemetry.instrumented_engine import InstrumentedEngine
        from openjarvis.telemetry.wrapper import instrumented_generate

        # `app.state.engine` may already be an InstrumentedEngine (the
        # common case when telemetry is wired in). If we then wrap it
        # with `instrumented_generate`, BOTH layers fire a
        # TELEMETRY_RECORD per call:
        #
        #   - InstrumentedEngine.generate() publishes a FULL record
        #     (energy_joules, GPU stats, token_counting_version, ...).
        #   - instrumented_generate() publishes a BARE record (timing +
        #     tokens only; no energy meter, no version stamp).
        #
        # The doubled count was the dominant driver of the bimodal
        # Wh/token distribution on the public leaderboard.
        #
        # The fix below is NOT "unwrap and call instrumented_generate":
        # that would have replaced "doubled records" with "every
        # request emits only a bare record with no energy / no version",
        # which the leaderboard's `current_methodology_only=True` filter
        # would then drop entirely. Instead, when the engine is already
        # an InstrumentedEngine, skip the wrapper and call `generate`
        # directly — InstrumentedEngine publishes the full per-record
        # event itself with energy + version intact. Only fall back to
        # the lightweight wrapper for engines that aren't already
        # instrumented.
        if isinstance(engine, InstrumentedEngine):
            result = engine.generate(
                messages,
                model=model,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                **kwargs,
            )
        else:
            result = instrumented_generate(
                engine,
                messages,
                model=model,
                bus=bus,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                **kwargs,
            )
    else:
        result = engine.generate(
            messages,
            model=model,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            **kwargs,
        )
    content = result.get("content", "")
    usage = result.get("usage", {})

    choice_msg = ChoiceMessage(role="assistant", content=content)
    # Include tool calls if present
    tool_calls = result.get("tool_calls")
    if tool_calls:
        choice_msg.tool_calls = [
            {
                "id": tc.get("id", ""),
                "type": "function",
                "function": {
                    "name": tc.get("name", ""),
                    "arguments": tc.get("arguments", "{}"),
                },
            }
            for tc in tool_calls
        ]

    return ChatCompletionResponse(
        model=model,
        choices=[
            Choice(
                message=choice_msg,
                finish_reason=result.get("finish_reason", "stop"),
            )
        ],
        usage=UsageInfo(
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
        ),
        complexity=complexity_info,
    )


# _handle_agent runs on a worker thread (via asyncio.to_thread) for both
# the streaming and non-streaming routes, so concurrent requests against
# the same shared agent execute on real OS threads and can genuinely
# interleave. A lock per agent *instance* serializes the
# override-run-restore critical section below so one request's temporary
# `model` override can never be read as another's "original" value (#759).
# Key by object identity rather than by the agent itself: custom agents may be
# unhashable or may not support weak references.  The values are weak so this
# registry retains neither the agent nor an idle lock.  A caller keeps the lock
# alive from lookup through the full override/run/restore critical section.
_agent_model_locks: "weakref.WeakValueDictionary[int, threading.Lock]" = (
    weakref.WeakValueDictionary()
)
_agent_model_locks_guard = threading.Lock()


def _get_agent_model_lock(agent: Any) -> threading.Lock:
    """Return the lock serializing model overrides for *agent*, creating it
    on first use. One lock per agent instance, not global, so unrelated
    agents don't serialize against each other."""
    agent_id = id(agent)
    with _agent_model_locks_guard:
        lock = _agent_model_locks.get(agent_id)
        if lock is None:
            lock = threading.Lock()
            _agent_model_locks[agent_id] = lock
        return lock


def _handle_agent(
    agent,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    bus=None,
    cancelled: threading.Event | None = None,
) -> ChatCompletionResponse:
    """Run through agent.

    When *trace_store* is set, the agent run is wrapped in a
    ``TraceCollector`` (mirroring ``system/orchestrator.py``) so every
    completion records a ``Trace`` to ``traces.db``. Previously this endpoint
    called ``agent.run()`` raw, so the server never produced traces:
    ``traces.db`` stayed empty and spec_search's cold-start gate
    (``check_readiness``, min 20 traces) could never open.
    """
    from openjarvis.agents._stubs import AgentContext
    from openjarvis.security import model_egress
    from openjarvis.server.chat_taint import conversation_taint

    # Build context from prior messages
    ctx = AgentContext()
    if len(req.messages) > 1:
        prior = _to_messages(req.messages[:-1])
        for m in prior:
            ctx.conversation.add(m)

    # Last message is the input; its pictures ride beside it
    # (BaseAgent._build_messages).
    input_text = req.messages[-1].content if req.messages else ""
    if req.messages and req.messages[-1].images:
        ctx.metadata["images"] = list(req.messages[-1].images)
    if req.use_tool:
        ctx.metadata["use_tool"] = req.use_tool

    # Override agent model for this request if the caller specified one.
    # Locked for the full override-run-restore cycle (#759): only the
    # override/restore lines racing wouldn't be enough, since agent.run()
    # itself reads self._model throughout the call.
    with _get_agent_model_lock(agent):
        original_model = agent._model
        if model:
            agent._model = model
        try:
            from openjarvis.server.stream_bridge import request_budget

            with (
                conversation_taint(agent, req.messages),
                request_budget(agent, req),
                model_egress.turn(
                    getattr(agent, "_executor", None), fresh=True, cancelled=cancelled,
                ),
            ):
                if trace_store is not None:
                    from openjarvis.traces.collector import TraceCollector

                    collector = TraceCollector(agent, store=trace_store, bus=bus)
                    result = collector.run(input_text, context=ctx)
                else:
                    result = agent.run(input_text, context=ctx)
        finally:
            agent._model = original_model

    usage = UsageInfo(
        prompt_tokens=result.metadata.get("prompt_tokens", 0),
        completion_tokens=result.metadata.get("completion_tokens", 0),
        total_tokens=result.metadata.get("total_tokens", 0),
    )

    # Include audio metadata if the agent produced audio (e.g. morning digest)
    audio_meta = None
    audio_path = result.metadata.get("audio_path", "")
    if audio_path:
        from pathlib import Path

        from openjarvis.server.models import AudioMeta

        if Path(audio_path).exists():
            audio_meta = AudioMeta(url="/api/digest/audio")

    return ChatCompletionResponse(
        model=model,
        choices=[
            Choice(
                message=ChoiceMessage(
                    role="assistant",
                    content=result.content,
                    audio=audio_meta,
                ),
                finish_reason="stop",
            )
        ],
        usage=usage,
        complexity=complexity_info,
    )


async def _handle_agent_stream(
    agent,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    bus=None,
    memory_service=None,
    app_config=None,
    engine=None,
):
    """Run the configured agent and return its result as an SSE response.

    Agents own the tool-execution loop, which is synchronous today.  Run that
    loop in a worker thread and stream its final answer once complete.  This
    keeps ``stream:true`` clients (including the desktop UI) on the same agent
    and configured toolkit as non-streaming requests instead of bypassing the
    agent and silently dropping server-side tools.

    Requests that explicitly supply OpenAI ``tools`` continue to use
    ``_handle_stream_tools`` so their raw tool-call deltas are preserved.

    With ``server.stream_events`` on (default off), the turn is handed to
    ``stream_bridge.create_agent_stream`` instead: the client then receives
    the named lifecycle events (``agent_turn_start``, ``inference_start`` /
    ``inference_end``, ``tool_call_start`` / ``tool_call_end``) as they
    happen, interleaved with the content chunks, rather than one content
    chunk after the whole turn has finished.
    """
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    query_text = ""
    for message in reversed(req.messages):
        if message.role == "user" and message.content:
            query_text = message.content
            break

    server_cfg = getattr(app_config, "server", None)
    if bus is not None and getattr(server_cfg, "stream_events", False):
        from openjarvis.server.stream_bridge import create_agent_stream

        def _on_complete(content: str) -> None:
            _record_completed_exchange(
                memory_service,
                query_text,
                content,
                bus=bus,
                source="server.chat.stream",
            )

        return await create_agent_stream(
            agent,
            bus,
            model,
            req,
            trace_store=trace_store,
            complexity_info=complexity_info,
            model_lock=_get_agent_model_lock(agent),
            on_complete=_on_complete,
        )

    async def generate():
        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(role="assistant"))],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        # The agent's engine calls report the shared door's queue position
        # through this listener; the thread's own context copy holds it.
        loop = asyncio.get_running_loop()
        positions: asyncio.Queue[tuple[str, QueueStatus | str]] = asyncio.Queue()
        answered: list[str] = []
        streamed: list[str] = []

        cancelled = threading.Event()

        def _run_agent():
            answered_model.set(answered)
            queue_listener.set(
                lambda status: loop.call_soon_threadsafe(
                    positions.put_nowait, ("status", status)
                )
            )
            # Each model token goes to the client as it arrives, not after the loop.
            token_listener.set(
                lambda text: loop.call_soon_threadsafe(
                    positions.put_nowait, ("token", text)
                )
            )
            return _handle_agent(
                agent,
                model,
                req,
                complexity_info,
                trace_store=trace_store,
                bus=bus,
                cancelled=cancelled,
            )

        # The turn's tool calls go to the client as the named events the app reads
        # (a made picture's name rides tool_call_end). The bus is shared by every
        # request; only this turn's threads carry `answered` in their context.
        from openjarvis.core.events import EventType

        def _tool_event(name: str):
            def _cb(event) -> None:
                if answered_model.get() is answered:
                    loop.call_soon_threadsafe(
                        positions.put_nowait, (name, dict(event.data))
                    )

            return _cb

        tool_events = [
            (EventType.TOOL_CALL_START, _tool_event("tool_call_start")),
            (EventType.TOOL_CALL_END, _tool_event("tool_call_end")),
            (EventType.TOOL_CALL_PROGRESS, _tool_event("tool_call_progress")),
        ]
        for event_type, cb in tool_events if bus is not None else []:
            bus.subscribe(event_type, cb)

        def _frame(kind: str, value) -> str:
            if kind == "token":
                streamed.append(value)
                return _chunk_frame(chunk_id, model, DeltaMessage(content=value), None)
            if kind == "status":
                return _sse_event("status", queue_event(value))
            if kind == "tool_call_start":
                # The text before a tool call is the model narrating its step, not the
                # answer: the app starts the answer over here, so the tail is cut
                # against the last turn's text only.
                streamed.clear()
            args = value.get("arguments")
            if kind == "tool_call_start" and not isinstance(args, str):
                value["arguments"] = json.dumps(args)
            return _sse_event(kind, value)

        work = asyncio.ensure_future(asyncio.to_thread(_run_agent))
        waiter = None
        try:
            while True:
                waiter = asyncio.ensure_future(positions.get())
                await asyncio.wait({work, waiter}, return_when=asyncio.FIRST_COMPLETED)
                if not waiter.done():
                    waiter.cancel()
                    break
                yield _frame(*waiter.result())
            response = await work
        except Exception as exc:
            for frame in _error_frames(chunk_id, model, exc):
                yield frame
            return

        finally:
            cancelled.set()
            if not work.done():
                work.cancel()
            if waiter is not None and not waiter.done():
                waiter.cancel()
            for event_type, cb in tool_events if bus is not None else []:
                bus.unsubscribe(event_type, cb)

        # Tokens and tool events still queued when the loop ended arrive before
        # the final frames.
        while not positions.empty():
            kind, value = positions.get_nowait()
            if kind != "status":
                yield _frame(kind, value)
        content = _response_content(response)
        # Only what the client has not already seen: all of it when nothing streamed
        # (a reasoning model, a non-streaming engine), the tail when the answer
        # grew past it. A streamed turn's own words stay, as shown.
        seen = "".join(streamed)
        rest = content[len(seen):] if content.startswith(seen) else ""
        if rest:
            yield _chunk_frame(chunk_id, model, DeltaMessage(content=rest), None)

        import json as _json

        finish_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(delta=DeltaMessage(), finish_reason="stop"),
            ],
        )
        finish_data = _json.loads(finish_chunk.model_dump_json())
        finish_data["usage"] = response.usage.model_dump()
        if engine is not None:
            # Same label as the direct paths, so the footer never guesses.
            use_cloud = await asyncio.to_thread(
                _uses_direct_cloud_router, engine, model
            )
            finish_data["telemetry"] = {
                "engine": _telemetry_engine(engine, model, use_cloud)
            }
            if not use_cloud:
                finish_data["telemetry"].update(
                    await _telemetry_model_name(engine, model, answered)
                )
        if complexity_info is not None:
            finish_data["complexity"] = complexity_info.model_dump()
        # ``_handle_agent`` already decided whether THIS run produced audio.
        # Streaming used to drop that, leaving clients no way to tell a digest
        # reply from any other, so the desktop UI asked /api/digest instead --
        # a global question that says a digest exists, not that this answer is
        # one. Carry the per-response answer here, like usage and complexity.
        audio_meta = response.choices[0].message.audio if response.choices else None
        if audio_meta is not None:
            finish_data["audio"] = audio_meta.model_dump()
        yield f"data: {_json.dumps(finish_data)}\n\n"

        _record_completed_exchange(
            memory_service,
            query_text,
            content,
            bus=bus,
            source="server.chat.stream",
        )
        yield "data: [DONE]\n\n"

    return TalkStreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _handle_stream_tools(
    engine,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    app_config=None,
    bus=None,
    memory_service=None,
):
    """Stream a raw OpenAI-compat function-calling response via SSE.

    Used when the client passes `tools` together with `stream:true`.  Sources
    tool_calls from ``engine.stream_full()`` (which forwards the tools to the
    backend and parses tool_calls out of the streamed response) and emits them
    as SSE deltas, bypassing the agent entirely.  This is the streaming mirror
    of the non-streaming ``_handle_direct`` tool path.

    Engines without a tool-aware ``stream_full`` override fall back to the
    base-class default (content tokens + a ``stop`` finish_reason, no
    tool_calls) — identical to the prior plain-stream behaviour, so this never
    regresses non-tool-capable engines.
    """
    messages = _to_messages(req.messages)
    messages = _stamp_latest_user(
        _ensure_identity_prompt(messages, app_config), app_config
    )
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    use_cloud = await asyncio.to_thread(_uses_direct_cloud_router, engine, model)
    telemetry_engine = _telemetry_engine(engine, model, use_cloud)
    query_text = ""
    for _m in reversed(req.messages):
        if _m.role == "user" and _m.content:
            query_text = _m.content
            break

    async def generate():
        full_content = ""
        # Send the role chunk first (OpenAI convention).
        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(role="assistant"))],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        finish_reason = "stop"
        try:
            async for sc in engine.stream_full(
                messages,
                model=model,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                tools=req.tools,
            ):
                if sc.content:
                    full_content += sc.content
                    content_chunk = ChatCompletionChunk(
                        id=chunk_id,
                        model=model,
                        choices=[StreamChoice(delta=DeltaMessage(content=sc.content))],
                    )
                    yield f"data: {content_chunk.model_dump_json()}\n\n"
                if sc.tool_calls:
                    tc_chunk = ChatCompletionChunk(
                        id=chunk_id,
                        model=model,
                        choices=[
                            StreamChoice(delta=DeltaMessage(tool_calls=sc.tool_calls))
                        ],
                    )
                    yield f"data: {tc_chunk.model_dump_json()}\n\n"
                if sc.finish_reason:
                    finish_reason = sc.finish_reason
        except Exception as exc:
            for frame in _error_frames(chunk_id, model, exc):
                yield frame
            return

        import json as _json

        finish_data = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(), finish_reason=finish_reason)],
        )
        finish_dict = _json.loads(finish_data.model_dump_json())
        # Tag the finish chunk with the engine label, matching _handle_stream
        # so UI/telemetry consumers see the same field on the tools path.
        finish_dict.setdefault("telemetry", {})
        finish_dict["telemetry"]["engine"] = telemetry_engine
        if complexity_info is not None:
            finish_dict["complexity"] = complexity_info.model_dump()
        yield f"data: {_json.dumps(finish_dict)}\n\n"
        if full_content:
            _record_completed_exchange(
                memory_service,
                query_text,
                full_content,
                bus=bus,
                source="server.chat.stream",
            )
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _handle_stream(
    engine,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    app_config=None,
    bus=None,
    memory_service=None,
):
    """Stream response using SSE format.

    This no-agent fallback streams straight from the engine, bypassing the
    ``TraceCollector``. When *trace_store* is set we accumulate the streamed
    tokens and record a minimal ``Trace`` once the stream completes
    successfully.
    """
    import time

    from openjarvis.server.cloud_router import stream_cloud, stream_local

    messages = _to_messages(req.messages)
    messages = _stamp_latest_user(
        _ensure_identity_prompt(messages, app_config), app_config
    )
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"

    # Last user message — recorded as the trace query.
    query_text = ""
    for _m in reversed(req.messages):
        if _m.role == "user" and _m.content:
            query_text = _m.content
            break

    # Route directly to the right backend — bypasses engine routing entirely
    # so broken MultiEngine state can never misdirect requests.
    use_cloud = await asyncio.to_thread(_uses_direct_cloud_router, engine, model)
    telemetry_engine = _telemetry_engine(engine, model, use_cloud)

    async def generate():
        started_at = time.time()
        full_content = ""
        answered: list[str] = []
        answered_model.set(answered)
        usage: dict[str, int] = {}
        answered_usage.set(usage)
        # Start with the configured route, then correct it below if the
        # MultiEngine safety path deliberately bypasses that route.
        actual_telemetry_engine = telemetry_engine
        # Send role chunk first
        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(
                    delta=DeltaMessage(role="assistant"),
                )
            ],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        try:
            # Cloud models → direct cloud API (reads keys from disk).
            # Local models → engine.stream() first so mock engines work in
            # tests.  Fall back to stream_local() only when the engine would
            # mis-route the request to a cloud backend (MultiEngine routing
            # confusion), which is detected by checking the routed engine's
            # is_cloud attribute.
            if use_cloud:
                token_iter = stream_cloud(
                    model, messages, req.temperature, req.max_tokens
                )
            else:
                # Use engine.stream() by default (preserves mock-engine
                # compatibility in tests).  Only fall back to stream_local()
                # when a real MultiEngine would mis-route the local model to a
                # cloud backend — detected via isinstance so mocks are not
                # accidentally matched.
                _use_local_fallback = False
                try:
                    from openjarvis.engine.multi import MultiEngine

                    _inner = getattr(engine, "_inner", engine)
                    if isinstance(_inner, MultiEngine):
                        _routed = _inner._engine_for(model)
                        if _routed is not None and getattr(_routed, "is_cloud", False):
                            _use_local_fallback = True
                except Exception:
                    pass
                if _use_local_fallback:
                    actual_telemetry_engine = "ollama"
                    token_iter = stream_local(
                        model, messages, req.temperature, req.max_tokens
                    )
                else:
                    token_iter = engine.stream(
                        messages,
                        model=model,
                        temperature=req.temperature,
                        max_tokens=req.max_tokens,
                    )
            async for token in token_iter:
                if isinstance(token, QueueStatus):
                    yield _sse_event("status", queue_event(token))
                    continue
                full_content += token
                chunk = ChatCompletionChunk(
                    id=chunk_id,
                    model=model,
                    choices=[
                        StreamChoice(
                            delta=DeltaMessage(content=token),
                        )
                    ],
                )
                yield f"data: {chunk.model_dump_json()}\n\n"
        except Exception as exc:
            for frame in _error_frames(chunk_id, model, exc):
                yield frame
            return

        # Record a trace for the completed stream (best-effort; never breaks
        # the response). Mirrors the agent path so streamed chats also
        # populate traces.db.
        if trace_store is not None and full_content:
            from openjarvis.traces.collector import record_response_trace

            record_response_trace(
                trace_store,
                query=query_text,
                result=full_content,
                model=model,
                engine=actual_telemetry_engine,
                started_at=started_at,
                ended_at=time.time(),
            )

        if full_content:
            _record_completed_exchange(
                memory_service,
                query_text,
                full_content,
                bus=bus,
                source="server.chat.stream",
            )

        # Send finish chunk with usage data if available
        import json as _json

        finish_data = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(
                    delta=DeltaMessage(),
                    finish_reason="stop",
                )
            ],
        )
        finish_dict = _json.loads(finish_data.model_dump_json())

        # Tag the finish chunk with the backend that actually yielded tokens,
        # including the explicit local fallback around a stale MultiEngine map.
        finish_dict.setdefault("telemetry", {})
        finish_dict["telemetry"]["engine"] = actual_telemetry_engine
        if not use_cloud:
            finish_dict["telemetry"].update(
                await _telemetry_model_name(engine, model, answered)
            )
        if usage:
            finish_dict["usage"] = UsageInfo(**usage).model_dump()

        if complexity_info is not None:
            finish_dict["complexity"] = complexity_info.model_dump()

        yield f"data: {_json.dumps(finish_dict)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/v1/models")
async def list_models(request: Request) -> ModelListResponse:
    """List selectable engine models for the installed-model picker.

    Direct cloud models live in the Cloud Models tab. Models advertised by a
    configured LiteLLM engine remain here because LiteLLM owns their routing
    and may use provider-qualified IDs that resemble OpenRouter IDs.
    """
    from openjarvis.server.cloud_router import is_cloud_model, list_local_models

    # Prefer engine.list_models() so mock engines work in tests.
    # Filter out direct-cloud model IDs that may appear via MultiEngine, but
    # retain provider-qualified IDs owned by configured engines like LiteLLM or NIM.
    # Fall back to direct Ollama query only when the engine returns nothing.
    engine = request.app.state.engine
    all_ids = await asyncio.to_thread(engine.list_models)
    known_models = set(all_ids)
    model_ids = [
        m
        for m in all_ids
        if not is_cloud_model(m)
        or _engine_key_for_model(engine, m) in ("litellm", "nim")
        or _local_engine_advertises(engine, m, known_models=known_models)
    ]
    if not model_ids:
        model_ids = await list_local_models()

    # Keep embed-only models out of the chat model picker. They still work for
    # memory/retrieval via the embedder path; putting them in /v1/models made
    # the UI auto-select nomic-embed-text and fail every generation with 400.
    model_ids = [m for m in model_ids if not is_embed_only_model(m)]
    # The served model first: the chat picker defaults to the first entry.
    served = getattr(request.app.state, "model", "")
    if served in model_ids:
        model_ids.remove(served)
        model_ids.insert(0, served)

    # Put the server's configured model first. The web UI auto-selects
    # chatModels[0] when it has no stored preference, so without this the
    # picker lands on whatever the engine happens to list first (e.g. a 1B
    # model) instead of [intelligence] default_model.
    active_model = getattr(request.app.state, "model", "")
    if active_model and active_model in model_ids:
        model_ids = [active_model] + [m for m in model_ids if m != active_model]

    # The door says which picture and video models it has and whether this caller may
    # use them; any failure leaves the key out, which the app reads as "not available".
    from openjarvis.core.door import door_media

    media = await asyncio.get_running_loop().run_in_executor(None, door_media)
    return ModelListResponse(
        data=[
            ModelObject(
                id=mid,
                owned_by=(
                    _engine_key_for_model(engine, mid)
                    if _engine_key_for_model(engine, mid) in ("litellm", "nim")
                    else "openjarvis"
                ),
                name=_display_name(engine, mid),
            )
            for mid in model_ids
        ],
        media=media,
    )


@router.post("/v1/models/pull")
async def pull_model(request: Request):
    """Pull / download a model from the Ollama registry."""
    body = await request.json()
    model_name = body.get("model", "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="'model' field is required")

    host = _ollama_model_host(request.app.state.engine)
    if host is None:
        raise HTTPException(
            status_code=501,
            detail="Model pulling is only supported with the Ollama engine",
        )

    import httpx as _httpx

    try:
        async with _httpx.AsyncClient(base_url=host, timeout=600.0) as client:
            resp = await client.post(
                "/api/pull",
                json={"name": model_name, "stream": False},
            )
        resp.raise_for_status()
    except (_httpx.ConnectError, _httpx.TimeoutException) as exc:
        raise HTTPException(status_code=502, detail=f"Ollama unreachable: {exc}")
    except _httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"Ollama error: {exc.response.text[:300]}",
        )

    return {"status": "ok", "model": model_name}


@router.delete("/v1/models/{model_name:path}")
async def delete_model(model_name: str, request: Request):
    """Delete a model from Ollama."""
    host = _ollama_model_host(request.app.state.engine, model_name=model_name)
    if host is None:
        raise HTTPException(
            status_code=501,
            detail="Model deletion requires an unambiguous Ollama host",
        )

    import httpx as _httpx

    try:
        async with _httpx.AsyncClient(base_url=host, timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                "/api/delete",
                json={"name": model_name},
            )
        resp.raise_for_status()
    except (_httpx.ConnectError, _httpx.TimeoutException) as exc:
        raise HTTPException(status_code=502, detail=f"Ollama unreachable: {exc}")
    except _httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"Ollama error: {exc.response.text[:300]}",
        )

    return {"status": "deleted", "model": model_name}


@router.post("/v1/cloud/reload")
async def reload_cloud_engine(request: Request):
    """Hot-reload cloud API keys and (re-)initialize the cloud engine.

    Called by the desktop app immediately after the user saves a cloud API
    key so that cloud models become available without a full app restart.
    """
    import os

    submitted_keys: dict[str, str] | None = None
    try:
        body = await request.json()
        raw_keys = body.get("keys") if isinstance(body, dict) else None
        if isinstance(raw_keys, dict):
            submitted_keys = {
                str(k): str(v)
                for k, v in raw_keys.items()
                if str(k).endswith("_API_KEY")
            }
    except Exception:
        submitted_keys = None

    if submitted_keys is not None:
        for key, value in submitted_keys.items():
            if value:
                os.environ[key] = value
            else:
                os.environ.pop(key, None)
    else:
        # Compatibility fallback for non-desktop/manual configurations.
        keys_path = get_config_dir() / "cloud-keys.env"
        if keys_path.exists():
            for raw_line in keys_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    val = v.strip()
                    if (val.startswith('"') and val.endswith('"')) or (
                        val.startswith("'") and val.endswith("'")
                    ):
                        if len(val) >= 2:
                            val = val[1:-1]
                    os.environ[k.strip()] = val

    # Try to build a fresh CloudEngine.
    try:
        from openjarvis.engine.cloud import CloudEngine
        from openjarvis.engine.multi import MultiEngine

        cloud = CloudEngine()
        if not cloud.health():
            return {
                "status": "no_cloud",
                "message": "No cloud models available (check API keys)",
            }
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

    # Locate the innermost engine, working through InstrumentedEngine layers.
    outer = request.app.state.engine
    inner = getattr(outer, "_inner", outer)

    if isinstance(inner, MultiEngine):
        # Replace or insert the cloud entry in the existing MultiEngine.
        new_engines = [(k, e) for k, e in inner._engines if k != "cloud"]
        new_engines.append(("cloud", cloud))
        inner._engines = new_engines
        inner._refresh_map()
    else:
        # Wrap the existing engine (which may be security-wrapped) with a new
        # MultiEngine that includes the cloud engine.
        engine_name = getattr(request.app.state, "engine_name", "local")
        new_multi = MultiEngine([(engine_name, inner), ("cloud", cloud)])
        if hasattr(outer, "_inner"):
            outer._inner = new_multi
        else:
            request.app.state.engine = new_multi
        request.app.state.engine_name = "multi"

    return {"status": "ok", "message": "Cloud engine reloaded"}


@router.get("/v1/savings")
async def savings(request: Request):
    """Return savings summary compared to cloud providers.

    Only includes telemetry from the current server session so that
    counters start at zero each time a new model + agent is launched.
    """
    from openjarvis.core.config import DEFAULT_CONFIG_DIR
    from openjarvis.server.savings import compute_savings, savings_to_dict
    from openjarvis.telemetry.aggregator import TelemetryAggregator

    db_path = DEFAULT_CONFIG_DIR / "telemetry.db"
    if not db_path.exists():
        empty = compute_savings(0, 0, 0)
        return savings_to_dict(empty)

    session_start = getattr(request.app.state, "session_start", None)

    agg = TelemetryAggregator(db_path)
    try:
        # current_methodology_only excludes pre-fix legacy rows from
        # the leaderboard's per-token efficiency numerator/denominator
        # — see the comment on _time_filter for the bimodal-Wh/token
        # background.
        summary = agg.summary(since=session_start, current_methodology_only=True)
        # Exclude cloud model tokens from savings — only local
        # inference counts toward cost savings.
        _cloud_prefixes = (
            "gpt-",
            "o1-",
            "o3-",
            "o4-",
            "claude-",
            "gemini-",
            "openrouter/",
        )
        local_models = [
            m
            for m in summary.per_model
            if not any(m.model_id.startswith(p) for p in _cloud_prefixes)
        ]
        result = compute_savings(
            prompt_tokens=sum(m.prompt_tokens for m in local_models),
            completion_tokens=sum(m.completion_tokens for m in local_models),
            total_calls=sum(m.call_count for m in local_models),
            session_start=session_start if session_start else 0.0,
            prompt_tokens_evaluated=sum(
                m.prompt_tokens_evaluated for m in local_models
            ),
        )
        return savings_to_dict(result)
    finally:
        agg.close()


@router.post("/v1/telemetry/reset")
async def reset_telemetry():
    """Clear all stored telemetry records.

    Useful after updating token-counting methodology — clears
    historical records that were computed under the old rules so
    that the savings dashboard and leaderboard submissions start
    fresh with corrected values.
    """
    from openjarvis.core.config import DEFAULT_CONFIG_DIR
    from openjarvis.telemetry.aggregator import TelemetryAggregator

    db_path = DEFAULT_CONFIG_DIR / "telemetry.db"
    if not db_path.exists():
        return {"status": "ok", "records_cleared": 0}

    agg = TelemetryAggregator(db_path)
    try:
        count = agg.clear()
    finally:
        agg.close()
    return {"status": "ok", "records_cleared": count}


@router.get("/v1/info")
async def server_info(request: Request):
    """Return server configuration: model, agent, engine, the agent's tools."""
    from openjarvis.tools._stubs import _first_sentence

    agent = getattr(request.app.state, "agent", None)
    agent_id = getattr(agent, "agent_id", None) if agent else None
    # Fall back to configured agent name if agent didn't instantiate
    if agent_id is None:
        agent_id = getattr(request.app.state, "agent_name", None)
    return {
        "model": getattr(request.app.state, "model", ""),
        "agent": agent_id,
        "engine": getattr(request.app.state, "engine_name", ""),
        "model_memory_gb": _model_memory_gb(),
        # Talk's tools menu in the cockpit lists these; it may switch any of them off
        # for a turn (talk_scope.TOOLS_OFF_HEADER).
        "tools": [
            {
                "name": t.spec.name,
                "about": _first_sentence(t.spec.description),
                "group": getattr(t, "group", "") or t.spec.category or "other",
            }
            for t in getattr(agent, "_tools", None) or []
            if t.spec.name != "tool_search"
        ],
    }


@functools.cache
def _model_memory_gb() -> float:
    """GB this computer can give a local model (VRAM, else RAM less the system's
    share); the model picker hides downloads bigger than it. Hardware does not
    change while the engine runs, and detecting it spawns ``nvidia-smi``."""
    from openjarvis.core.config import _available_memory_gb, detect_hardware

    return round(_available_memory_gb(detect_hardware()), 1)


@router.get("/v1/images/{name}")
async def get_image(name: str):
    """A picture ``image_generate`` saved in this engine's own folder; only the name
    shape the tool writes is served, so no path from the URL reaches the disk."""
    from openjarvis.tools.image_tool import IMAGE_NAME, images_dir

    path = images_dir() / name
    if not IMAGE_NAME.fullmatch(name) or not path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(path, media_type="image/png")


@router.get("/v1/videos/{name}")
async def get_video(name: str):
    """A video ``video_generate`` saved in this engine's own folder; only the name
    shape the tool writes is served, so no path from the URL reaches the disk.
    ``FileResponse`` answers Range requests, which the browser's player seeks with."""
    from openjarvis.tools.video_tool import VIDEO_NAME, videos_dir

    path = videos_dir() / name
    if not VIDEO_NAME.fullmatch(name) or not path.is_file():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(path, media_type="video/mp4")


#: What each save format is sent as.
DOCUMENT_FORMATS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "docx",
    ),
    "pdf": ("application/pdf", "pdf"),
}


@router.get("/v1/documents/{name}")
async def get_document(name: str, format: str = "md"):  # noqa: A002
    """A document ``document_write`` saved, rendered as the person saves it: the
    Markdown source kept, Word and PDF made from it on each request."""
    from urllib.parse import quote

    from fastapi.responses import Response

    from openjarvis.tools.document_tool import file_stem, load_document

    doc = load_document(name)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if format not in DOCUMENT_FORMATS:
        raise HTTPException(status_code=400, detail="format is md, docx or pdf")
    from openjarvis.documents import render

    renderer = {"md": render.to_markdown, "docx": render.to_docx, "pdf": render.to_pdf}
    data = await asyncio.to_thread(renderer[format], doc["title"], doc["markdown"])
    media_type, ext = DOCUMENT_FORMATS[format]
    filename = f"{file_stem(doc['title'])}.{ext}"
    # filename* carries accents; the plain one is for clients that ignore it.
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_")
    disposition = (
        f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        data, media_type=media_type, headers={"Content-Disposition": disposition}
    )


@router.get("/livez")
async def livez():
    """Process liveness only: never touches the engine, so probing it cannot
    wake a model that loads on its first connection."""
    return {"status": "ok"}


@router.get("/health")
async def health(request: Request):
    """Health check endpoint."""
    engine = request.app.state.engine
    healthy = engine.health()
    if not healthy:
        raise HTTPException(status_code=503, detail="Engine unhealthy")
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Channel endpoints
# ---------------------------------------------------------------------------


@router.get("/v1/channels")
async def list_channels(request: Request):
    """List available messaging channels."""
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        return {"channels": [], "message": "Channel bridge not configured"}
    channels = bridge.list_channels()
    return {"channels": channels, "status": bridge.status().value}


@router.post("/v1/channels/send")
async def channel_send(request: Request):
    """Send a message to a channel."""
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        raise HTTPException(status_code=503, detail="Channel bridge not configured")

    body = await request.json()
    channel_name = body.get("channel", "")
    content = body.get("content", "")
    conversation_id = body.get("conversation_id", "")

    if not channel_name or not content:
        raise HTTPException(
            status_code=400,
            detail="'channel' and 'content' are required",
        )

    ok = bridge.send(channel_name, content, conversation_id=conversation_id)
    if not ok:
        raise HTTPException(status_code=502, detail="Failed to send message")
    return {"status": "sent", "channel": channel_name}


@router.get("/v1/channels/status")
async def channel_status(request: Request):
    """Return channel bridge connection status."""
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        return {"status": "not_configured"}
    return {"status": bridge.status().value}


# ---------------------------------------------------------------------------
# Security scan endpoint
# ---------------------------------------------------------------------------


@router.get("/v1/security/scan")
async def security_scan():
    """Run a read-only security environment audit and return findings."""
    from openjarvis.cli.scan_cmd import PrivacyScanner

    scanner = PrivacyScanner()
    results = await asyncio.to_thread(scanner.run_all)
    return {
        "has_warnings": any(r.status == "warn" for r in results),
        "has_failures": any(r.status == "fail" for r in results),
        "findings": [
            {
                "name": r.name,
                "status": r.status,
                "message": r.message,
                "platform": r.platform,
            }
            for r in results
        ],
    }


__all__ = ["router"]
