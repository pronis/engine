"""The owner's own sensitive list drives auto-detection (patch #18).

``auto_detect_taint`` guessed with generic regexes, so any email address on a
fetched page labelled the turn PII and cost it ``web_search``.
``security.sensitive_terms_file`` names what is actually sensitive here, and
``security.taint_generic_patterns = false`` drops the guesswork once it does.
The file holds real personal data, so it never lives in the repo — and a
missing one means "no configured list", never a crash.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from openjarvis.core.config import JarvisConfig, SecurityConfig
from openjarvis.security.taint import (
    TaintLabel,
    auto_detect_taint,
    configure_detector,
    sensitive_rules,
)


@pytest.fixture(autouse=True)
def _upstream_detector():
    """Every test starts and ends at the upstream state."""
    configure_detector(None)
    yield
    configure_detector(None)


def _configure(tmp_path: Path, body: str, *, generic: bool = True) -> Path:
    listing = tmp_path / "sensitive.txt"
    listing.write_text(body, encoding="utf-8")
    configure_detector(
        SecurityConfig(
            sensitive_terms_file=str(listing), taint_generic_patterns=generic
        )
    )
    return listing


class TestDefaults:
    def test_config_defaults_are_upstream(self) -> None:
        security = JarvisConfig().security
        assert security.taint_generic_patterns is True
        assert security.sensitive_terms_file.endswith("sensitive.txt")

    def test_nothing_configured_is_generic_only(self) -> None:
        assert sensitive_rules() == ()
        assert auto_detect_taint("mail bob@example.com").has(TaintLabel.PII)
        assert not auto_detect_taint("nothing to see here")

    def test_a_missing_file_is_not_an_error(self, tmp_path: Path) -> None:
        configure_detector(
            SecurityConfig(sensitive_terms_file=str(tmp_path / "absent.txt"))
        )
        assert sensitive_rules() == ()
        assert not auto_detect_taint("nothing to see here")

    def test_a_mock_config_cannot_switch_detection_off(self) -> None:
        from unittest.mock import MagicMock

        configure_detector(MagicMock())
        assert auto_detect_taint("mail bob@example.com").has(TaintLabel.PII)


class TestConfiguredList:
    def test_a_literal_matches_case_insensitively(self, tmp_path: Path) -> None:
        _configure(tmp_path, "Testing Guild\n")
        assert auto_detect_taint("welcome to the TESTING guild").has(TaintLabel.PII)
        assert not auto_detect_taint("welcome to the other guild")

    def test_the_secret_prefix_labels_secret(self, tmp_path: Path) -> None:
        _configure(tmp_path, "secret: hunter-two-passphrase\npii: alex\n")
        assert auto_detect_taint("use hunter-two-passphrase").labels == frozenset(
            {TaintLabel.SECRET}
        )
        assert auto_detect_taint("ask alex").labels == frozenset({TaintLabel.PII})

    def test_a_slashed_entry_is_a_regex(self, tmp_path: Path) -> None:
        _configure(tmp_path, r"/BE\d{2}(?:[ ]?\d{4}){3}/" + "\n", generic=False)
        assert auto_detect_taint("BE68 5390 0754 7034").has(TaintLabel.PII)
        assert not auto_detect_taint("BE68 is a road")

    def test_comments_and_blank_lines_are_ignored(self, tmp_path: Path) -> None:
        _configure(tmp_path, "# a comment\n\n   \nsam\n")
        assert len(sensitive_rules()) == 1

    def test_a_broken_regex_is_skipped_not_fatal(self, tmp_path: Path) -> None:
        _configure(tmp_path, "/[unclosed/\nsam\n")
        assert len(sensitive_rules()) == 1
        assert auto_detect_taint("ask sam").has(TaintLabel.PII)

    def test_an_edit_takes_effect_without_a_restart(self, tmp_path: Path) -> None:
        import os

        listing = _configure(tmp_path, "sam\n")
        assert not auto_detect_taint("ask alex")
        listing.write_text("sam\nalex\n", encoding="utf-8")
        os.utime(listing, (0, 0))  # a new mtime, whichever way the clock went
        assert auto_detect_taint("ask alex").has(TaintLabel.PII)


class TestGenericFloor:
    def test_on_by_default_alongside_the_list(self, tmp_path: Path) -> None:
        _configure(tmp_path, "sam\n")
        assert auto_detect_taint("mail bob@example.com").has(TaintLabel.PII)

    def test_off_leaves_only_the_configured_list(self, tmp_path: Path) -> None:
        _configure(tmp_path, "sam\n", generic=False)
        # The false positive this patch exists for: a fetched page carrying
        # somebody else's email no longer costs the turn its web_search.
        assert not auto_detect_taint("mail bob@example.com")
        assert not auto_detect_taint("SSN: 123-45-6789")
        assert auto_detect_taint("ask sam").has(TaintLabel.PII)

    def test_off_still_labels_what_the_list_names(self, tmp_path: Path) -> None:
        from openjarvis.security.taint import check_taint

        _configure(tmp_path, "secret: hunter-two-passphrase\n", generic=False)
        taint = auto_detect_taint("the key is hunter-two-passphrase")
        assert check_taint("web_search", taint) is not None


class TestWiring:
    def test_load_config_configures_the_detector(self) -> None:
        import openjarvis.core.config as config_mod

        text = Path(config_mod.__file__).read_text(encoding="utf-8")
        assert "configure_detector(cfg.security)" in text

    def test_the_list_is_never_in_the_repo(self) -> None:
        # It is real personal data; the default path is under the config dir.
        assert not (Path(__file__).resolve().parents[2] / "sensitive.txt").exists()
