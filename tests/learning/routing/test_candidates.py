"""Tests for the router's candidate list and the skill model binding."""

from __future__ import annotations

import json

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import ModelRegistry
from openjarvis.core.types import ModelSpec
from openjarvis.learning.routing.candidates import (
    candidate_models,
    parse_llmfit_models,
    resolve_skill_model,
)
from openjarvis.skills.types import SkillManifest

SMALL = "fake-small:1b"
LARGE = "fake-large:70b"


@pytest.fixture
def two_models():
    """Two fake models the size-based rules can actually tell apart."""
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
    yield SMALL, LARGE


class TestLlmfitParsing:
    def test_envelope(self) -> None:
        payload = json.dumps(
            {"models": [{"name": SMALL, "params_b": 1.0}, {"name": LARGE}]}
        )
        assert parse_llmfit_models(payload) == [SMALL, LARGE]

    def test_bare_list_and_duplicates(self) -> None:
        assert parse_llmfit_models([{"name": SMALL}, {"name": SMALL}]) == [SMALL]

    def test_row_without_name_is_skipped(self) -> None:
        assert parse_llmfit_models({"models": [{"params_b": 7.0}]}) == []

    def test_garbage_is_not_fatal(self) -> None:
        assert parse_llmfit_models("not json") == []
        assert parse_llmfit_models(None) == []


class TestCandidateModels:
    def test_flag_off_offers_only_the_configured_model(self) -> None:
        cfg = JarvisConfig()
        cfg.learning.routing.candidates = [SMALL, LARGE]
        assert candidate_models(cfg, current=SMALL) == [SMALL]

    def test_flag_on_offers_the_configured_list(self) -> None:
        cfg = JarvisConfig()
        cfg.learning.routing.enabled = True
        cfg.learning.routing.candidates = [SMALL, LARGE]
        assert candidate_models(cfg, current=SMALL) == [SMALL, LARGE]

    def test_flag_on_reads_the_llmfit_file(self, tmp_path) -> None:
        path = tmp_path / "llmfit.json"
        path.write_text(json.dumps({"models": [{"name": LARGE}]}), encoding="utf-8")
        cfg = JarvisConfig()
        cfg.learning.routing.enabled = True
        cfg.learning.routing.candidates_file = str(path)
        assert candidate_models(cfg, current=SMALL) == [SMALL, LARGE]

    def test_missing_llmfit_file_falls_back_to_named_models(self, tmp_path) -> None:
        cfg = JarvisConfig()
        cfg.learning.routing.enabled = True
        cfg.learning.routing.candidates_file = str(tmp_path / "absent.json")
        cfg.intelligence.fallback_model = LARGE
        assert candidate_models(cfg, current=SMALL) == [SMALL, LARGE]

    def test_no_config_is_not_fatal(self) -> None:
        assert candidate_models(None, current=SMALL) == [SMALL]


class TestResolveSkillModel:
    def test_explicit_model_wins_over_candidates(self, two_models) -> None:
        manifest = SkillManifest(name="s", model="other:3b", tier="small")
        assert resolve_skill_model(manifest, [SMALL, LARGE]) == "other:3b"

    def test_small_tier_picks_the_smallest_candidate(self, two_models) -> None:
        manifest = SkillManifest(name="s", tier="small")
        assert resolve_skill_model(manifest, [LARGE, SMALL]) == SMALL

    def test_large_tier_picks_the_largest_candidate(self, two_models) -> None:
        manifest = SkillManifest(name="s", tier="deep")
        assert resolve_skill_model(manifest, [SMALL, LARGE]) == LARGE

    def test_unknown_tier_and_no_binding_use_the_default(self, two_models) -> None:
        assert (
            resolve_skill_model(
                SkillManifest(name="s", tier="medium"), [SMALL, LARGE], default=SMALL
            )
            == SMALL
        )
        assert resolve_skill_model(SkillManifest(name="s"), [SMALL, LARGE]) == ""
