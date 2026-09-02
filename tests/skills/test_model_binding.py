"""A skill's model:/tier:/escalate_to: binding, and escalation on step failure."""

from __future__ import annotations

from typing import List

import pytest

from openjarvis.core.types import ToolResult
from openjarvis.skills.executor import SkillExecutor
from openjarvis.skills.loader import load_skill, load_skill_markdown
from openjarvis.skills.types import SkillManifest, SkillStep

SMALL = "fake-small:1b"
LARGE = "fake-large:70b"


class _ModelSensitiveToolExecutor:
    """Fails every call until the bound model is the large one."""

    def __init__(self, model: str = SMALL) -> None:
        self.model = model
        self.calls: List[str] = []

    def execute(self, call) -> ToolResult:
        self.calls.append(self.model)
        ok = self.model == LARGE
        return ToolResult(
            tool_name=call.name,
            content="answered" if ok else "context window exceeded",
            success=ok,
        )


def _manifest(**kwargs) -> SkillManifest:
    return SkillManifest(
        name="probe",
        steps=[SkillStep(tool_name="think", output_key="out")],
        **kwargs,
    )


class TestManifestParsing:
    def test_toml_fields(self, tmp_path) -> None:
        path = tmp_path / "probe.toml"
        path.write_text(
            "[skill]\n"
            'name = "probe"\n'
            f'model = "{SMALL}"\n'
            'tier = "small"\n'
            f'escalate_to = "{LARGE}"\n',
            encoding="utf-8",
        )
        manifest = load_skill(path)
        assert (manifest.model, manifest.tier, manifest.escalate_to) == (
            SMALL,
            "small",
            LARGE,
        )

    def test_markdown_frontmatter_fields(self, tmp_path) -> None:
        path = tmp_path / "SKILL.md"
        path.write_text(
            "---\n"
            "name: probe\n"
            "description: a probe skill\n"
            'tier: "deep"\n'
            f'escalate_to: "{LARGE}"\n'
            "---\n\nBody.\n",
            encoding="utf-8",
        )
        manifest = load_skill_markdown(path)
        assert manifest.tier == "deep"
        assert manifest.escalate_to == LARGE

    def test_binding_is_signed_only_when_used(self) -> None:
        plain = SkillManifest(name="probe")
        assert b"escalate_to" not in plain.manifest_bytes()
        bound = SkillManifest(name="probe", escalate_to=LARGE)
        assert bound.manifest_bytes() != plain.manifest_bytes()


class TestSkillExecutorBinding:
    def test_no_binder_leaves_a_failed_step_failed(self) -> None:
        tools = _ModelSensitiveToolExecutor()
        result = SkillExecutor(tools).run(_manifest(escalate_to=LARGE))

        assert result.success is False
        assert result.escalated_to == ""
        assert tools.calls == [SMALL]

    def test_escalation_retries_the_failed_step_on_the_larger_model(self) -> None:
        tools = _ModelSensitiveToolExecutor()

        def bind(model: str) -> bool:
            tools.model = model or SMALL
            return True

        result = SkillExecutor(tools, model_binder=bind).run(
            _manifest(escalate_to=LARGE)
        )

        assert result.success is True
        assert result.escalated_to == LARGE
        assert tools.calls == [SMALL, LARGE]
        # The binding is released once the skill is done.
        assert tools.model == SMALL

    def test_escalation_fires_once(self) -> None:
        tools = _ModelSensitiveToolExecutor()
        bound: List[str] = []

        def bind(model: str) -> bool:
            bound.append(model)
            return True  # never actually switches the model

        manifest = SkillManifest(
            name="probe",
            escalate_to=LARGE,
            steps=[
                SkillStep(tool_name="think", output_key="a"),
                SkillStep(tool_name="think", output_key="b"),
            ],
        )
        result = SkillExecutor(tools, model_binder=bind).run(manifest)

        assert result.success is False
        assert bound == [LARGE, ""]
        assert tools.calls == [SMALL, SMALL]

    def test_explicit_model_is_bound_before_the_first_step(self) -> None:
        tools = _ModelSensitiveToolExecutor()

        def bind(model: str) -> bool:
            tools.model = model or SMALL
            return True

        result = SkillExecutor(tools, model_binder=bind).run(_manifest(model=LARGE))

        assert result.success is True
        assert tools.calls == [LARGE]

    def test_tier_binds_through_the_candidate_list(self) -> None:
        pytest.importorskip("openjarvis.learning.routing.candidates")
        tools = _ModelSensitiveToolExecutor()

        def bind(model: str) -> bool:
            tools.model = model or SMALL
            return True

        from openjarvis.core.registry import ModelRegistry
        from openjarvis.core.types import ModelSpec

        for key, params in ((SMALL, 1.0), (LARGE, 70.0)):
            ModelRegistry.register_value(
                key,
                ModelSpec(
                    model_id=key,
                    name=key,
                    parameter_count_b=params,
                    context_length=8192,
                ),
            )

        executor = SkillExecutor(
            tools, model_binder=bind, model_candidates=[SMALL, LARGE]
        )
        result = executor.run(_manifest(tier="large"))

        assert result.success is True
        assert tools.calls == [LARGE]

    def test_a_binder_that_raises_does_not_break_the_run(self) -> None:
        tools = _ModelSensitiveToolExecutor(model=LARGE)

        def bind(model: str) -> bool:
            raise RuntimeError("engine busy")

        result = SkillExecutor(tools, model_binder=bind).run(_manifest(model=SMALL))

        assert result.success is True
        assert tools.calls == [LARGE]


class TestBuilderWiring:
    """`_bind_skill_models` installs the binder only behind the flag."""

    class _Manager:
        def __init__(self) -> None:
            self.binder = None
            self.candidates: List[str] = []

        def set_model_binder(self, binder, *, candidates=None) -> None:
            self.binder = binder
            self.candidates = list(candidates or [])

    def _tools(self):
        from openjarvis.tools.llm_tool import LLMTool

        return [LLMTool(model=SMALL)]

    def test_flag_off_installs_nothing(self) -> None:
        from openjarvis.core.config import JarvisConfig
        from openjarvis.system.builder import _bind_skill_models

        manager = self._Manager()
        config = JarvisConfig()
        config.learning.routing.candidates = [SMALL, LARGE]

        _bind_skill_models(config, manager, self._tools())

        assert manager.binder is None

    def test_flag_on_binds_model_bearing_tools(self) -> None:
        from openjarvis.core.config import JarvisConfig
        from openjarvis.system.builder import _bind_skill_models

        manager = self._Manager()
        config = JarvisConfig()
        config.learning.routing.enabled = True
        config.learning.routing.candidates = [SMALL, LARGE]
        config.intelligence.default_model = SMALL
        tools = self._tools()

        _bind_skill_models(config, manager, tools)

        assert manager.candidates == [SMALL, LARGE]
        assert manager.binder(LARGE) is True
        assert tools[0]._model == LARGE
        # "" restores the model the tool was built with.
        manager.binder("")
        assert tools[0]._model == SMALL
