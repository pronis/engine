"""Desktop builds must not read or embed repository credentials."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TAURI = ROOT / "frontend" / "src-tauri"
DUMMY = "test-only-desktop-engine-credential"


@pytest.mark.parametrize(
    "relative_path",
    [
        "frontend/src-tauri/build.rs",
        "frontend/src-tauri/src/lib.rs",
    ],
)
def test_desktop_build_has_no_engine_token_inputs(relative_path: str) -> None:
    source = (ROOT / relative_path).read_text(encoding="utf-8")
    assert "OPENJARVIS_ENGINE_TOKEN" not in source, relative_path
    assert "engine-read-token" not in source, relative_path


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_installer_discards_legacy_repo_credentials(platform: str) -> None:
    script = ROOT / "scripts" / platform / "build-installer.sh"
    legacy_lines = [
        line
        for line in script.read_text(encoding="utf-8").splitlines()
        if "OPENJARVIS_ENGINE_TOKEN" in line
    ]
    assert legacy_lines == [
        "unset OPENJARVIS_ENGINE_TOKEN OPENJARVIS_ENGINE_TOKEN_FILE"
    ]


def test_failed_clone_does_not_offer_an_unquoted_shell_command() -> None:
    source = (TAURI / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "Clone manually: git clone" not in source


@pytest.fixture
def desktop_build_script(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("rustc is needed for the isolated build-script test")

    home = tmp_path / "home"
    home.mkdir()
    toolchain_keys = (
        "PATH",
        "LD_LIBRARY_PATH",
        "SystemRoot",
        "RUSTUP_HOME",
        "RUSTUP_TOOLCHAIN",
    )
    env = {key: os.environ[key] for key in toolchain_keys if key in os.environ}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        TMPDIR=str(tmp_path),
        TEMP=str(tmp_path),
        RUSTUP_AUTO_INSTALL="0",
    )
    rustup = shutil.which("rustup")
    if rustup and os.path.samefile(rustc, rustup) and "RUSTUP_HOME" not in env:
        pytest.skip("set RUSTUP_HOME to use rustup with a temporary HOME")

    # Exercise build.rs with only the unrelated OAuth and Tauri parts stubbed.
    # This avoids Cargo dependencies, desktop libs and a real user HOME.
    source = (TAURI / "build.rs").read_text(encoding="utf-8")
    (tmp_path / "build.rs").write_text(
        source + "\nmod tauri_build { pub fn build() {} }\n", encoding="utf-8"
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "google_client.rs").write_text(
        "use std::path::{Path, PathBuf};\n"
        "pub fn default_path(_: Option<&str>) -> Option<PathBuf> { None }\n"
        "pub fn read_client(_: &Path) -> Option<(String, String)> { None }\n",
        encoding="utf-8",
    )
    executable = tmp_path / ("build.exe" if os.name == "nt" else "build")
    subprocess.run(
        [rustc, "--edition=2021", "build.rs", "-o", str(executable)],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    return executable, env


@pytest.mark.parametrize(
    "token_input", ["default-file", "explicit-file", "explicit-env"]
)
def test_desktop_build_does_not_export_dummy_repo_token(
    desktop_build_script: tuple[Path, dict[str, str]], tmp_path: Path, token_input: str
) -> None:
    executable, env = desktop_build_script
    if token_input == "default-file":
        token_file = Path(env["HOME"]) / ".config" / "pronis" / "engine-read-token"
        token_file.parent.mkdir(parents=True)
        token_file.write_text(DUMMY, encoding="utf-8")
    elif token_input == "explicit-file":
        token_file = tmp_path / "dummy-token"
        token_file.write_text(DUMMY, encoding="utf-8")
        env["OPENJARVIS_ENGINE_TOKEN_FILE"] = str(token_file)
    else:
        env["OPENJARVIS_ENGINE_TOKEN"] = DUMMY

    result = subprocess.run(
        [str(executable)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    output = result.stdout + result.stderr
    assert DUMMY not in output
    assert "OPENJARVIS_ENGINE_TOKEN" not in output


@pytest.mark.parametrize(
    "repo",
    [
        f"https://{DUMMY}@git.example/o/r.git",
        f"https://test:{DUMMY}@git.example/o/r.git",
        f"https://git.example/o/r.git?token={DUMMY}",
        f"https://git.example/o/r.git#{DUMMY}",
        f"ssh://git:{DUMMY}@git.example/o/r.git",
        f"{DUMMY}@git.example:o/r.git",
        f"https://git.example%40{DUMMY}/o/r.git",
    ],
)
def test_build_rejects_repo_with_credentials_without_echoing_input(
    desktop_build_script: tuple[Path, dict[str, str]], repo: str
) -> None:
    executable, env = desktop_build_script
    result = subprocess.run(
        [str(executable)],
        cwd=executable.parent,
        env=dict(env, OPENJARVIS_ENGINE_REPO=repo),
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    assert DUMMY not in output
    assert result.returncode != 0
    assert "OPENJARVIS_ENGINE_REPO must be a credential-free" in output


@pytest.mark.parametrize(
    "repo",
    [
        "",
        "https://git.example/org/project.git",
        "https://[::1]:3000/org/project.git",
        "ssh://git@git.example:2222/org/project.git",
        "git@git.example:org/project.git",
    ],
)
def test_build_accepts_credential_free_repo(
    desktop_build_script: tuple[Path, dict[str, str]], repo: str
) -> None:
    executable, env = desktop_build_script
    subprocess.run(
        [str(executable)],
        cwd=executable.parent,
        env=dict(env, OPENJARVIS_ENGINE_REPO=repo),
        check=True,
    )
