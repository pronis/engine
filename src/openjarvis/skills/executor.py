"""SkillExecutor — runs skill steps sequentially through ToolExecutor."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.skills.security import validate_capabilities
from openjarvis.skills.types import SkillManifest, SkillStep
from openjarvis.tools._stubs import ToolExecutor

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class SkillResult:
    skill_name: str = ""
    success: bool = True
    step_results: List[ToolResult] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)
    # Model the run escalated to after a step failed, "" when it did not.
    escalated_to: str = ""


# Resolver callback: given a skill name and the current context, returns a SkillResult.
SkillResolver = Callable[[str, Dict[str, Any]], SkillResult]

# Model binder: bind *model* for the steps that follow, returning whether it
# took effect. Called with "" to restore whatever was bound before the skill.
ModelBinder = Callable[[str], bool]


class SkillExecutor:
    """Execute a skill manifest step-by-step.

    Each step's arguments_template supports ``{key}`` placeholders
    that are resolved from the context dict (populated by prior step outputs).
    """

    def __init__(
        self,
        tool_executor: ToolExecutor,
        *,
        bus: Optional[EventBus] = None,
        allowed_capabilities: Optional[Set[str]] = None,
        model_binder: Optional[ModelBinder] = None,
        model_candidates: Optional[List[str]] = None,
    ) -> None:
        self._tool_executor = tool_executor
        self._bus = bus
        self._skill_resolver: Optional[SkillResolver] = None
        # Without a binder a manifest's model/escalate_to are inert and a
        # failed step ends the run, which is the behavior skills always had.
        self._model_binder: Optional[ModelBinder] = model_binder
        # The models a ``tier:`` binding may resolve to.
        self._model_candidates: List[str] = list(model_candidates or [])
        # None means "no capability policy" — every skill runs, matching the
        # behavior before capability enforcement existed. Pass a set (even an
        # empty one) to enforce: skills whose required_capabilities are not a
        # subset of it are blocked before any step runs.
        self._allowed_capabilities: Optional[Set[str]] = allowed_capabilities

    def set_skill_resolver(self, resolver: SkillResolver) -> None:
        """Register a callback used to delegate ``skill_name`` steps."""
        self._skill_resolver = resolver

    def run(
        self,
        manifest: SkillManifest,
        *,
        initial_context: Optional[Dict[str, Any]] = None,
    ) -> SkillResult:
        """Execute all steps in a skill manifest."""
        missing = (
            validate_capabilities(manifest, self._allowed_capabilities)
            if self._allowed_capabilities is not None
            else []
        )
        if missing:
            if self._bus:
                self._bus.publish(
                    EventType.SKILL_EXECUTE_START,
                    {"skill": manifest.name, "steps": len(manifest.steps)},
                )
                self._bus.publish(
                    EventType.SKILL_EXECUTE_END,
                    {"skill": manifest.name, "success": False},
                )
            return SkillResult(
                skill_name=manifest.name,
                success=False,
                step_results=[
                    ToolResult(
                        tool_name=manifest.name,
                        content=(
                            f"Blocked: skill '{manifest.name}' requires "
                            f"capabilities {missing} that were not granted "
                            "for this session."
                        ),
                        success=False,
                    )
                ],
                context=dict(initial_context or {}),
            )

        ctx: Dict[str, Any] = dict(initial_context or {})
        all_results: List[ToolResult] = []
        target = self._skill_model(manifest)
        bound = bool(target) and self._bind(target)
        escalated_to = ""

        if self._bus:
            self._bus.publish(
                EventType.SKILL_EXECUTE_START,
                {"skill": manifest.name, "steps": len(manifest.steps)},
            )

        try:
            for i, step in enumerate(manifest.steps):
                step_id = step.tool_name or step.skill_name

                # Render template
                try:
                    rendered = self._render_template(step.arguments_template, ctx)
                except Exception as exc:
                    result = ToolResult(
                        tool_name=step_id,
                        content=f"Template rendering error: {exc}",
                        success=False,
                    )
                    all_results.append(result)
                    break

                result = self._run_step(manifest, step, i, rendered, ctx)

                if not result.success and manifest.escalate_to and not escalated_to:
                    # One escalation per run: a bigger model gets a single
                    # retry of the step that failed, then the run ends as before.
                    if self._bind(manifest.escalate_to):
                        escalated_to = manifest.escalate_to
                        bound = True
                        LOGGER.info(
                            "Skill %s: step %s failed, retrying on %s",
                            manifest.name,
                            step_id,
                            escalated_to,
                        )
                        result = self._run_step(manifest, step, i, rendered, ctx)

                all_results.append(result)

                if not result.success:
                    break

                # Store output in context
                if step.output_key:
                    ctx[step.output_key] = result.content
        finally:
            if bound:
                self._bind("")

        success = all(r.success for r in all_results)

        if self._bus:
            self._bus.publish(
                EventType.SKILL_EXECUTE_END,
                {"skill": manifest.name, "success": success},
            )

        return SkillResult(
            skill_name=manifest.name,
            success=success,
            step_results=all_results,
            context=ctx,
            escalated_to=escalated_to,
        )

    def _skill_model(self, manifest: SkillManifest) -> str:
        """Resolve the manifest's ``model:``/``tier:`` binding, "" when unbound."""
        if self._model_binder is None:
            return ""
        from openjarvis.learning.routing.candidates import resolve_skill_model

        return resolve_skill_model(manifest, self._model_candidates)

    def _bind(self, model: str) -> bool:
        """Ask the binder for *model*; no binder means no model binding."""
        if self._model_binder is None:
            return False
        try:
            return bool(self._model_binder(model))
        except Exception as exc:
            LOGGER.warning("Model binder rejected %r: %s", model, exc)
            return False

    def _run_step(
        self,
        manifest: SkillManifest,
        step: SkillStep,
        index: int,
        rendered: str,
        ctx: Dict[str, Any],
    ) -> ToolResult:
        """Run one step, delegating to the sub-skill resolver when it names one."""
        if step.skill_name:
            return self._run_sub_skill(
                step.skill_name, rendered, ctx, manifest.name, index
            )
        tool_call = ToolCall(
            id=f"skill_{manifest.name}_{index}",
            name=step.tool_name,
            arguments=rendered,
        )
        return self._tool_executor.execute(tool_call)

    def _run_sub_skill(
        self,
        skill_name: str,
        rendered_args: str,
        parent_ctx: Dict[str, Any],
        parent_skill: str,
        step_index: int,
    ) -> ToolResult:
        """Invoke the skill resolver and convert its result to a ToolResult."""
        if self._skill_resolver is None:
            return ToolResult(
                tool_name=skill_name,
                content=f"No skill resolver registered for sub-skill '{skill_name}'",
                success=False,
            )

        # Parse rendered args and merge into a copy of the parent context
        try:
            args: Dict[str, Any] = json.loads(rendered_args)
        except json.JSONDecodeError:
            args = {}

        child_ctx = {**parent_ctx, **args}

        sub_result: SkillResult = self._skill_resolver(skill_name, child_ctx)

        # Expose the final context value under the first output_key, or the
        # last step's content, as the synthetic "content" of this ToolResult.
        content: Any = ""
        if sub_result.context:
            # Return the last stored value from the child's context that is
            # not already in the parent context (i.e. the output of the sub-skill).
            new_keys = [k for k in sub_result.context if k not in parent_ctx]
            if new_keys:
                content = sub_result.context[new_keys[-1]]
            else:
                content = (
                    list(sub_result.context.values())[-1] if sub_result.context else ""
                )
        elif sub_result.step_results:
            content = sub_result.step_results[-1].content

        return ToolResult(
            tool_name=skill_name,
            content=content,
            success=sub_result.success,
        )

    @staticmethod
    def _render_template(template: str, ctx: Dict[str, Any]) -> str:
        """Simple {key} placeholder rendering."""

        def _replace(match: re.Match) -> str:
            key = match.group(1)
            val = ctx.get(key, match.group(0))
            if isinstance(val, str):
                return val
            return json.dumps(val)

        return re.sub(r"\{(\w+)\}", _replace, template)


__all__ = ["ModelBinder", "SkillExecutor", "SkillResolver", "SkillResult"]
