"""OrchestratorAgent — multi-turn agent with tool-calling loop.

Supports two modes:

- **function_calling** (default): Uses OpenAI-format tool definitions and
  parses ``tool_calls`` from the engine response.
- **structured**: Uses a THOUGHT/TOOL/INPUT/FINAL_ANSWER text format
  (like ReAct) with a canonical system prompt from the orchestrator
  prompt registry.  This is the format used by the SFT/GRPO training
  pipelines, making the Orchestrator a distinctive trainable agent type.
"""

from __future__ import annotations

import concurrent.futures
import contextvars
import json
import logging
import re
from dataclasses import replace
from typing import Any, Callable, List, Optional

from openjarvis.agents import turn_stop
from openjarvis.agents._stubs import AgentContext, AgentResult, ToolUsingAgent
from openjarvis.agents.loop_guard import LOOP_STOPPED_ASK, LOOP_STOPPED_NOTE
from openjarvis.core.events import EventBus
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role, ToolCall, ToolResult
from openjarvis.engine._base import ModelConsentError
from openjarvis.engine._stubs import InferenceEngine, token_listener
from openjarvis.tools._stubs import REFUSED_ASK, BaseTool

logger = logging.getLogger(__name__)

# A model asked about a current event answered "I couldn't find anything" without
# searching (friend report, 2026-12-24). Only the opening of a reply is read: a
# long answer that mentions finding nothing is not a search claim.
_SEARCH_CLAIMS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:could\s?n[o'’]t|could not|can[n'’]t|cannot|can not|did\s?n[o'’]t|"
        r"did not|unable to)\s+(?:find|locate|verify|confirm)\b",
        r"\bI\s+found\s+(?:no|nothing)\b",
        r"\bno\s+(?:credible|reliable|verified|reputable|recent)\s+"
        r"(?:reports?|sources?|information|news|results?|articles?|evidence)\b",
        r"\bnothing\s+(?:credible|came up|turned up)\b",
        r"\bmy\s+(?:web\s+)?search(?:es)?\b",
        r"\bn'ai\s+(?:rien\s+)?trouv\w*",
        r"\baucune?\s+(?:information|source|article|r[ée]sultat|trace)",
        r"\bik\s+(?:kon|heb)\s+(?:geen|niets)\b",
        r"\bgeen\s+(?:berichten|betrouwbare|bronnen|informatie|resultaten)\b",
    )
)
_SEARCH_CLAIM_WINDOW = 400
# The image tool refuses a longer prompt.
_PICTURE_PROMPT_MAX = 2000
_PICTURE_PROMPT_ASK = (
    "Do not answer the request above yet. An image generator that sees neither this"
    " conversation nor its pictures will carry it out. Write its prompt, at most 120"
    " words: the scene the request asks for, with what the pictures show worked into it"
    " (each thing, its colour). Do not just describe the pictures. Reply with the"
    " prompt only."
)


def _claims_a_search(content: str) -> bool:
    head = content[:_SEARCH_CLAIM_WINDOW]
    return any(p.search(head) for p in _SEARCH_CLAIMS)


def _repeats(tool_calls: List[ToolCall]) -> dict[int, ToolResult]:
    """A refusal per call repeating an earlier one of the same reply, by ``id()``.

    Arguments are compared as parsed JSON, so key order and spacing do not hide
    a repeat.
    """
    seen: set[tuple[str, str]] = set()
    out: dict[int, ToolResult] = {}
    for tc in tool_calls:
        try:
            args = json.dumps(json.loads(tc.arguments or "{}"), sort_keys=True)
        except (TypeError, ValueError):
            args = tc.arguments or ""
        key = (tc.name, args)
        if key in seen:
            out[id(tc)] = ToolResult(
                tool_name=tc.name,
                content=(
                    f"Not run: the same '{tc.name}' call, with the same arguments,"
                    " is already in this reply, and its result is the one given for"
                    " it. Make each call once."
                ),
                success=False,
            )
        seen.add(key)
    return out


def _protocol_marker_view(text: str) -> str:
    """Mask fenced THOUGHT/INPUT examples without changing character offsets."""
    field = ""
    fence: tuple[str, int] | None = None
    lines = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip(" \t")
        if fence is not None:
            char, length = fence
            if re.fullmatch(
                rf"{re.escape(char)}{{{length},}}[ \t]*", stripped.rstrip("\r\n")
            ):
                fence = None
            else:
                line = re.sub(r"[^\r\n]", " ", line)
        else:
            marker = re.match(
                r"(THOUGHT|TOOL|INPUT|FINAL[_ ]?ANSWER):[ \t]*",
                stripped,
                re.IGNORECASE,
            )
            if marker:
                field = marker.group(1).upper()
                stripped = stripped[marker.end() :]
            if field in {"THOUGHT", "INPUT"}:
                opening = re.match(r"(`{3,}|~{3,})", stripped)
                if opening:
                    value = opening.group(1)
                    fence = (value[0], len(value))
        lines.append(line)
    return "".join(lines)


@AgentRegistry.register("orchestrator")
class OrchestratorAgent(ToolUsingAgent):
    """Multi-turn agent that routes between tools and the LLM.

    Implements a tool-calling loop:
    1. Send messages with tool definitions to the engine.
    2. If the response contains tool_calls, execute them and loop.
    3. If no tool_calls, return the final answer.
    4. Stop after ``max_turns`` iterations.

    In **structured** mode the agent instead uses a
    ``THOUGHT: / TOOL: / INPUT: / FINAL_ANSWER:`` text protocol
    identical to the format used by the orchestrator SFT/GRPO
    training pipelines.
    """

    agent_id = "orchestrator"
    _default_temperature = 0.7
    _default_max_tokens = 1024
    _default_max_turns = 10

    def __init__(
        self,
        engine: InferenceEngine,
        model: str,
        *,
        tools: Optional[List[BaseTool]] = None,
        bus: Optional[EventBus] = None,
        max_turns: Optional[int] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        mode: str = "function_calling",
        system_prompt: Optional[str] = None,
        prompt_builder: Optional[Any] = None,
        parallel_tools: bool = True,
        interactive: bool = False,
        confirm_callback=None,
        capability_policy: Optional[Any] = None,
        agent_id: Optional[str] = None,
        rate_limiter: Optional[Any] = None,
        before_tool_call: Optional[Callable[[str, dict[str, Any]], bool]] = None,
    ) -> None:
        super().__init__(
            engine,
            model,
            tools=tools,
            bus=bus,
            max_turns=max_turns,
            temperature=temperature,
            max_tokens=max_tokens,
            interactive=interactive,
            confirm_callback=confirm_callback,
            prompt_builder=prompt_builder,
            capability_policy=capability_policy,
            agent_id=agent_id,
            rate_limiter=rate_limiter,
        )
        self._mode = mode
        self._system_prompt = system_prompt
        self._parallel_tools = parallel_tools
        self._before_tool_call = before_tool_call

    def _stopped_result(
        self, turns: int, tool_results: list[ToolResult]
    ) -> AgentResult:
        self._emit_turn_end(turns=turns, stopped=True)
        return AgentResult(
            content="",
            tool_results=tool_results,
            turns=turns,
            metadata={"stopped": True},
        )

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        if self._mode == "structured":
            return self._run_structured(input, context, **kwargs)
        return self._run_function_calling(input, context, **kwargs)

    # ------------------------------------------------------------------
    # Governance hook
    # ------------------------------------------------------------------

    @staticmethod
    def _governance_denial(tool_name: str, reason: str) -> ToolResult:
        return ToolResult(
            tool_name=tool_name,
            content=(
                f"[Governance] Tool '{tool_name}' was not approved ({reason}). "
                "Adjust your plan and try a different approach."
            ),
            success=False,
        )

    def _check_tool_allowed(self, tc: ToolCall) -> Optional[ToolResult]:
        """Call before_tool_call hook if set.

        Returns None to allow execution, or a denial ToolResult to inject
        instead of running the tool. Only a literal ``True`` allows; any other
        return value (including truthy non-bools such as ``"deny"`` or a
        decision object), invalid arguments, and hook failures deny execution
        so a governance integration cannot fail open.
        """
        if self._before_tool_call is None:
            return None

        try:
            tool_args = json.loads(tc.arguments) if tc.arguments else {}
        except (json.JSONDecodeError, TypeError):
            return self._governance_denial(tc.name, "invalid tool arguments")
        if not isinstance(tool_args, dict):
            return self._governance_denial(tc.name, "tool arguments are not an object")

        try:
            allowed = self._before_tool_call(tc.name, tool_args)
        except Exception:
            logger.exception("before_tool_call hook failed for tool %s", tc.name)
            return self._governance_denial(tc.name, "governance check failed")
        if allowed is True:
            return None
        if not isinstance(allowed, bool):
            logger.warning(
                "before_tool_call hook returned non-bool %s for tool %s; denying",
                type(allowed).__name__,
                tc.name,
            )
        return self._governance_denial(tc.name, "policy denied the call")

    # ------------------------------------------------------------------
    # Structured mode (THOUGHT/TOOL/INPUT/FINAL_ANSWER)
    # ------------------------------------------------------------------

    def _run_structured(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._emit_turn_start(input)

        # Build system prompt
        if self._system_prompt:
            sys_prompt = self._system_prompt
        else:
            from openjarvis.learning.intelligence.orchestrator.prompt_registry import (
                build_system_prompt,
            )

            sys_prompt = build_system_prompt(tools=self._tools)

        messages = self._build_messages(input, context, system_prompt=sys_prompt)

        all_tool_results: list[ToolResult] = []
        turns = 0

        for _turn in range(self._max_turns):
            if turn_stop.stopped():
                return self._stopped_result(turns, all_tool_results)
            turns += 1

            if self._loop_guard:
                messages = self._loop_guard.compress_context(messages)

            result = self._generate(messages)
            content = result.get("content", "")

            parsed = self._parse_structured_response(content)

            # FINAL_ANSWER -> done
            if parsed["final_answer"]:
                self._emit_turn_end(turns=turns)
                return AgentResult(
                    content=parsed["final_answer"],
                    tool_results=all_tool_results,
                    turns=turns,
                )

            # TOOL -> execute
            if parsed["tool"]:
                messages.append(Message(role=Role.ASSISTANT, content=content))

                tool_call = ToolCall(
                    id=f"orch_{turns}",
                    name=parsed["tool"],
                    arguments=self._normalize_structured_tool_input(
                        parsed["tool"],
                        parsed["input"],
                    ),
                )
                denial = self._check_tool_allowed(tool_call)
                if denial is not None:
                    tool_result = denial
                else:
                    # Same loop-guard check as function-calling mode: without
                    # it a model repeating one call was only stopped by
                    # max_turns.
                    verdict = (
                        self._loop_guard.check_call(tool_call.name, tool_call.arguments)
                        if self._loop_guard
                        else None
                    )
                    if verdict is not None and verdict.blocked:
                        tool_result = self._executor.refuse(
                            tool_call, f"Loop guard: {verdict.reason}"
                        )
                    else:
                        tool_result = self._executor.execute(tool_call)
                all_tool_results.append(tool_result)

                if tool_result.success:
                    observation = f"Observation: {tool_result.content}"
                else:
                    observation = (
                        f"Observation: Tool '{tool_result.tool_name}' failed: "
                        f"{tool_result.content}"
                    )
                messages.append(Message(role=Role.USER, content=observation))
                continue

            # Neither -> treat content as final answer
            self._emit_turn_end(turns=turns)
            return AgentResult(
                content=content,
                tool_results=all_tool_results,
                turns=turns,
            )

        # Max turns exceeded
        return self._max_turns_result(all_tool_results, turns)

    def _normalize_structured_tool_input(
        self,
        tool_name: str,
        raw_input: str,
    ) -> str:
        """Map unambiguous structured text input to a string parameter."""
        if not raw_input:
            return "{}"

        try:
            parsed_input = json.loads(raw_input)
        except json.JSONDecodeError:
            invalid_json = True
            string_value = raw_input
        else:
            invalid_json = False
            if isinstance(parsed_input, dict):
                return raw_input
            # INPUT is a text protocol. A non-object JSON value such as 42,
            # true, null, or [1, 2] may still be the intended text for a tool's
            # string parameter. Quoted JSON strings are decoded to remove only
            # their surrounding quotes; other values retain their source text.
            string_value = parsed_input if isinstance(parsed_input, str) else raw_input

        tool_spec = None
        for candidate in reversed(self._tools):
            candidate_spec = candidate.spec
            if candidate_spec.name == tool_name:
                tool_spec = candidate_spec
                break
        if tool_spec is None:
            return raw_input

        parameters = tool_spec.parameters
        parameter_container_type = parameters.get("type")
        if parameter_container_type not in (None, "object"):
            return raw_input

        properties = parameters.get("properties", {})
        required = parameters.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            return raw_input

        if len(required) == 1 and required[0] in properties:
            parameter_name = required[0]
        elif not required and len(properties) == 1:
            parameter_name = next(iter(properties))
        else:
            return raw_input

        parameter_schema = properties[parameter_name]
        if not isinstance(parameter_schema, dict):
            return raw_input
        parameter_type = parameter_schema.get("type")
        accepts_string = parameter_type == "string" or (
            isinstance(parameter_type, list) and "string" in parameter_type
        )
        if not accepts_string:
            return raw_input

        allow_object_text = (
            tool_spec.metadata.get("structured_allow_object_text") is True
        )
        starts_like_object = raw_input.lstrip("\ufeff \t\r\n").startswith("{")
        if invalid_json and starts_like_object and not allow_object_text:
            return raw_input

        return json.dumps({parameter_name: string_value})

    @staticmethod
    def _parse_structured_response(text: str) -> dict:
        """Parse THOUGHT/TOOL/INPUT/FINAL_ANSWER from model output."""
        result = {
            "thought": "",
            "tool": "",
            "input": "",
            "final_answer": "",
        }
        markers = _protocol_marker_view(text)

        def field_value(match: re.Match) -> str:
            start, end = match.span(1)
            return text[start:end].strip()

        next_field = r"(?=^[ \t]*(?:THOUGHT|TOOL|INPUT|FINAL[_ ]?ANSWER):|\Z)"
        flags = re.DOTALL | re.IGNORECASE | re.MULTILINE
        thought_match = re.search(
            rf"^[ \t]*THOUGHT:[ \t]*(.*?){next_field}",
            markers,
            flags,
        )
        if thought_match:
            result["thought"] = field_value(thought_match)

        # Field markers only count at the start of a line. Unanchored, prose
        # inside THOUGHT such as "I need a tool: search" or "before the final
        # answer: ..." was parsed as a real TOOL / FINAL_ANSWER field.
        final_match = re.search(
            r"^[ \t]*FINAL[_ ]?ANSWER:[ \t]*(.*)",
            markers,
            flags,
        )
        if final_match:
            result["final_answer"] = field_value(final_match)
            return result

        tool_match = re.search(
            r"^[ \t]*TOOL:[ \t]*([^\r\n]*)",
            markers,
            re.IGNORECASE | re.MULTILINE,
        )
        if tool_match:
            result["tool"] = field_value(tool_match)

        input_match = re.search(
            rf"^[ \t]*INPUT:[ \t]*(.*?){next_field}",
            markers,
            flags,
        )
        if input_match:
            result["input"] = field_value(input_match)

        return result

    # ------------------------------------------------------------------
    # Function-calling mode (original behaviour)
    # ------------------------------------------------------------------

    def _tool_to_use(self, context: Optional[AgentContext]):
        """The available tool `context.metadata["use_tool"]` names, else None."""
        name = context.metadata.get("use_tool") if context is not None else None
        return self._tool_to_use_named(name) if name else None

    def _tool_to_use_named(self, name: str):
        """The available tool called *name*, else None."""
        return next(
            (t for t in self._tools if t.spec.name == name and t.available()), None
        )

    @staticmethod
    def _direct_call(tool, text: str) -> dict:
        required = tool.spec.parameters.get("required") or []
        args = {required[0]: text} if required else {}
        return {
            "id": "call_use_tool",
            "name": tool.spec.name,
            "arguments": json.dumps(args),
        }

    def _picture_prompt(self, messages: list[Message]) -> str:
        """What to draw, written by the model from the pictures in the conversation.

        For a box that draws from words only, where the person's own ("based on these 4
        images") would draw something unrelated to them. Empty when there is no
        picture or the model wrote nothing the tool takes.
        """
        if not any(m.images for m in messages):
            return ""
        last = messages[-1]
        ask = replace(last, content=f"{last.text}\n\n{_PICTURE_PROMPT_ASK}")
        heard = token_listener.set(None)  # a working note, never part of the answer
        try:
            said = self._generate([*messages[:-1], ask]).get("content") or ""
        finally:
            token_listener.reset(heard)
        said = self._strip_think_tags(said).strip()
        return said if len(said) <= _PICTURE_PROMPT_MAX else ""

    def _run_function_calling(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._emit_turn_start(input)

        # Build initial messages
        messages = self._build_messages(
            input,
            context,
            system_prompt=self._system_prompt,
        )

        all_tool_results: list[ToolResult] = []
        turns = 0
        total_prompt_tokens = 0
        total_completion_tokens = 0
        # The app's Image button names a tool the turn's first call must use.
        must_use = self._tool_to_use(context)
        name = context.metadata.get("use_tool") if context is not None else None
        if name and must_use is None:
            # The chip is on but the tool is not here: say so, never let the model
            # improvise a reason (2026-11-14).
            content = (
                f"The {name} tool is not available on this computer,"
                " so this message was not sent to the model."
            )
            self._emit_turn_end(turns=0, content_length=len(content))
            return AgentResult(content=content, tool_results=[], turns=0)

        search_checked = False
        for _turn in range(self._max_turns):
            if turn_stop.stopped():
                return self._stopped_result(turns, all_tool_results)
            turns += 1

            if self._loop_guard:
                messages = self._loop_guard.compress_context(messages)

            # Build generate kwargs
            gen_kwargs: dict[str, Any] = {}
            # OpenAI-format tool definitions, read per call so a tool the executor
            # gained mid-run is offered on the next one.
            openai_tools = (
                self._executor.get_openai_tools(messages) if self._tools else []
            )
            if openai_tools:
                gen_kwargs["tools"] = openai_tools
            forced = must_use is not None and turns == 1
            if forced:
                gen_kwargs["tools"] = [must_use.to_openai_function()]
                gen_kwargs["tool_choice"] = "required"

            try:
                result = self._generate(messages, **gen_kwargs)
            except Exception:
                if turn_stop.stopped():
                    return self._stopped_result(turns, all_tool_results)
                raise
            if turn_stop.stopped():
                return self._stopped_result(turns, all_tool_results)

            # Accumulate token usage
            usage = result.get("usage", {})
            total_prompt_tokens += usage.get("prompt_tokens", 0)
            total_completion_tokens += usage.get("completion_tokens", 0)

            content = result.get("content", "")
            raw_tool_calls = result.get("tool_calls", [])
            if forced and not any(
                tc.get("name") == must_use.spec.name for tc in raw_tool_calls
            ):
                # A model that answers in words (a small one said it cannot make
                # images, 2026-11-11) still has the tool called, with the
                # person's own words as its main argument.
                asked = input
                # Pictures the tool hands over itself need no words of their own.
                sends = getattr(must_use, "sends_attached", lambda: False)
                if must_use.spec.name == "image_generate" and not sends():
                    asked = self._picture_prompt(messages) or input
                content, raw_tool_calls = "", [self._direct_call(must_use, asked)]

            # A final answer that claims a search nobody ran has the search run
            # now, once, and the model answers from its result.
            search = self._tool_to_use_named("web_search")
            if (
                not raw_tool_calls
                and search is not None
                and not search_checked
                and not all_tool_results
                and _claims_a_search(content)
            ):
                search_checked = True
                content, raw_tool_calls = "", [self._direct_call(search, input)]

            # No tool calls -> check continuation, then final answer
            if not raw_tool_calls:
                content = self._check_continuation(result, messages)
                content = self._strip_think_tags(content)
                self._emit_turn_end(turns=turns, content_length=len(content))
                return AgentResult(
                    content=content,
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={
                        "prompt_tokens": total_prompt_tokens,
                        "completion_tokens": total_completion_tokens,
                        "total_tokens": total_prompt_tokens + total_completion_tokens,
                    },
                )

            # Build ToolCall objects from raw dicts
            tool_calls = [
                ToolCall(
                    id=tc.get("id", f"call_{i}"),
                    name=tc.get("name", ""),
                    arguments=tc.get("arguments", "{}"),
                )
                for i, tc in enumerate(raw_tool_calls)
            ]

            # Append assistant message with tool calls
            messages.append(
                Message(
                    role=Role.ASSISTANT,
                    content=content,
                    tool_calls=tool_calls,
                )
            )

            # A small model emits the same call twice in one reply (2026-11-12: two
            # identical `code` calls, so two approval cards): run the first only.
            repeats = _repeats(tool_calls)

            # Execute each tool (with loop guard check) and append results
            if self._parallel_tools and len(tool_calls) > 1:
                # Governance callbacks often wrap stateful policy engines and
                # are not assumed to be thread-safe. Evaluate them in request
                # order before dispatching the approved tool work in parallel.
                results_map: dict[int, tuple[ToolCall, ToolResult]] = {}
                approved_calls: list[ToolCall] = []
                for tc in tool_calls:
                    if id(tc) in repeats:
                        results_map[id(tc)] = (tc, repeats[id(tc)])
                        continue
                    denial = self._check_tool_allowed(tc)
                    if denial is None:
                        approved_calls.append(tc)
                    else:
                        results_map[id(tc)] = (tc, denial)

                def _exec_tool(tc: ToolCall) -> tuple:
                    if self._loop_guard:
                        verdict = self._loop_guard.check_call(
                            tc.name,
                            tc.arguments,
                        )
                        if verdict.blocked:
                            return tc, self._executor.refuse(
                                tc, f"Loop guard: {verdict.reason}"
                            )
                    return tc, self._executor.execute(tc)

                if approved_calls:
                    with concurrent.futures.ThreadPoolExecutor(
                        max_workers=len(approved_calls),
                    ) as pool:
                        # A pool thread starts with an empty context: without a
                        # copy each, a tool loses the turn and MEMORY_WRITES.
                        futures = {
                            pool.submit(
                                contextvars.copy_context().run, _exec_tool, tc
                            ): tc
                            for tc in approved_calls
                        }
                        for future in concurrent.futures.as_completed(futures):
                            tc_orig = futures[future]
                            results_map[id(tc_orig)] = future.result()

                # Append results in original order
                for tc in tool_calls:
                    _, tool_result = results_map[id(tc)]
                    all_tool_results.append(tool_result)
                    messages.append(
                        Message(
                            role=Role.TOOL,
                            content=tool_result.content,
                            tool_call_id=tc.id,
                            name=tc.name,
                        )
                    )
            else:
                # Sequential execution
                for tc in tool_calls:
                    if turn_stop.stopped():
                        break
                    # Governance hook check before execution; a repeat is refused too.
                    denial = repeats.get(id(tc)) or self._check_tool_allowed(tc)
                    if denial is not None:
                        all_tool_results.append(denial)
                        messages.append(
                            Message(
                                role=Role.TOOL,
                                content=denial.content,
                                tool_call_id=tc.id,
                                name=tc.name,
                            )
                        )
                        continue

                    # Loop guard check before execution
                    if self._loop_guard:
                        verdict = self._loop_guard.check_call(
                            tc.name,
                            tc.arguments,
                        )
                        if verdict.blocked:
                            tool_result = self._executor.refuse(
                                tc, f"Loop guard: {verdict.reason}"
                            )
                            all_tool_results.append(tool_result)
                            messages.append(
                                Message(
                                    role=Role.TOOL,
                                    content=tool_result.content,
                                    tool_call_id=tc.id,
                                    name=tc.name,
                                )
                            )
                            continue

                    tool_result = self._executor.execute(tc)
                    all_tool_results.append(tool_result)

                    # Append tool response message
                    messages.append(
                        Message(
                            role=Role.TOOL,
                            content=tool_result.content,
                            tool_call_id=tc.id,
                            name=tc.name,
                        )
                    )

            if turn_stop.stopped():
                return self._stopped_result(turns, all_tool_results)

            # The owner refused a card: no tool runs any more this turn, so the
            # model answers now instead of spending the turns on refused calls.
            if getattr(self._executor, "refused", False):
                break
            # The model called again after the guard refused it: more turns only
            # repeat the refusal, one model round each (18 rounds, 2026-12-21).
            if self._loop_guard is not None and self._loop_guard.stuck:
                break

            # A tool that only starts background work (research) has nothing more
            # for the model to say; given another turn, a small model narrated
            # findings the run had not produced yet (2026-10-23). Its own words end
            # the turn instead.
            round_results = all_tool_results[-len(tool_calls) :]
            if all(r.success and r.metadata.get("ends_turn") for r in round_results):
                content = "\n\n".join(r.content for r in round_results)
                self._emit_turn_end(turns=turns, content_length=len(content))
                return AgentResult(
                    content=content,
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={
                        "prompt_tokens": total_prompt_tokens,
                        "completion_tokens": total_completion_tokens,
                        "total_tokens": total_prompt_tokens + total_completion_tokens,
                    },
                )

        # Max turns exceeded: one last call with no tools, so the owner gets the
        # best answer from what the tools returned instead of a bare notice.
        if turn_stop.stopped():
            return self._stopped_result(turns, all_tool_results)
        refused = bool(getattr(self._executor, "refused", False))
        looped = not refused and self._loop_guard is not None and self._loop_guard.stuck
        final_content = self._strip_think_tags(content) if content else ""
        wrap_up = self._wrap_up_answer(
            messages,
            ask=REFUSED_ASK if refused else LOOP_STOPPED_ASK if looped else None,
        )
        if turn_stop.stopped():
            return self._stopped_result(turns, all_tool_results)
        if wrap_up is not None:
            final_content, extra = wrap_up
            total_prompt_tokens += extra.get("prompt_tokens", 0)
            total_completion_tokens += extra.get("completion_tokens", 0)
        stopped_early = refused or looped
        if looped:
            final_content = "\n\n".join(
                x for x in (final_content, LOOP_STOPPED_NOTE) if x
            )
        self._emit_turn_end(turns=turns, max_turns_exceeded=not stopped_early)
        return AgentResult(
            content=final_content or "Maximum turns reached without a final answer.",
            tool_results=all_tool_results,
            turns=turns,
            metadata={
                "max_turns_exceeded": not stopped_early,
                "loop_stopped": looped,
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "total_tokens": total_prompt_tokens + total_completion_tokens,
            },
        )

    def _wrap_up_answer(
        self, messages: list[Message], ask: Optional[str] = None
    ) -> Optional[tuple[str, dict]]:
        """Ask once, offering no tools, for the best answer so far.

        Goes through ``_generate`` like every loop call, so the caps, the ledger
        and the bus see it. Any failure returns None and the caller keeps the
        bare notice.
        """
        ask = Message(
            role=Role.USER,
            content=ask
            or (
                "No more tools are available. Answer the request now with the "
                "facts the tools returned above. If something is missing, name "
                "it after the answer."
            ),
        )
        try:
            result = self._generate([*messages, ask])
        except ModelConsentError:
            if turn_stop.stopped():
                return None
            raise
        except Exception:
            logger.exception("Wrap-up call after max turns failed")
            return None
        text = self._strip_think_tags(result.get("content", "") or "")
        if not text.strip() or result.get("tool_calls"):
            return None
        return text, result.get("usage", {})


__all__ = ["OrchestratorAgent"]
