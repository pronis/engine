"""The engine copy each desktop installer bundles must build, or the app never starts.

The app installs its engine on first start with `uv sync`, which builds this
project from the bundled copy. hatchling refuses that build when a
`force-include` source or the readme is missing, so a path added to
pyproject.toml without being added to the installers' `git archive` list
breaks every new install (configs/openjarvis/examples did, from 2026-11-26).
This test archives exactly what each script archives and checks every path
the build reads is there.
"""

from __future__ import annotations

import re
import subprocess
import tarfile
from io import BytesIO
from pathlib import Path

import pytest
import tomllib

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ["scripts/linux/build-installer.sh", "scripts/windows/build-installer.sh"]


def _archived_paths(script: Path) -> list[str]:
    """The pathspecs after `archive "$OPENJARVIS_ENGINE_BRANCH"`, lines joined."""
    text = script.read_text(encoding="utf-8").replace("\\\n", " ")
    match = re.search(r'archive "\$OPENJARVIS_ENGINE_BRANCH"\s+([^|]+)\|', text)
    assert match, f"{script} no longer archives the engine the way this test reads it"
    return match.group(1).split()


def _build_inputs() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    forced = project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    return [project["project"]["readme"], *forced]


def test_the_build_reads_some_paths():
    inputs = _build_inputs()
    assert "configs/openjarvis/examples" in inputs and len(inputs) >= 5


@pytest.mark.parametrize("script", SCRIPTS)
def test_each_installer_bundles_every_path_the_build_reads(script):
    paths = _archived_paths(ROOT / script)
    assert "src" in paths and "pyproject.toml" in paths
    tar = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "HEAD", *paths],
        capture_output=True,
        check=True,
    ).stdout
    names = set(tarfile.open(fileobj=BytesIO(tar)).getnames())
    missing = [
        p
        for p in _build_inputs()
        if p not in names and not any(n.startswith(p + "/") for n in names)
    ]
    assert not missing, (
        f"{script} bundles an engine that cannot build; "
        f"add to its archive list: {missing}"
    )
