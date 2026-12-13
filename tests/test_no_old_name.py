"""No tracked file says the old product name (`hai`) outside ALLOWED.

The engine is a fork: only lines that carried the old name were touched.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = re.compile(r"(?<![a-z])hai(?![a-z])", re.IGNORECASE)

ANDROID = (
    "frontend/src-tauri-android/gen/android/app/src/main/java/com/openjarvis/staff"
)
ALLOWED = {
    "tests/test_no_old_name.py": "this file",
    "README.md": "link to Stanford HAI, an unrelated institute",
    "docs/index.md": "link to Stanford HAI, an unrelated institute",
    # A list that denies, or a header that only narrows, never loses a spelling.
    "src/openjarvis/security/approval_policy.py": "SECRET_ROOTS: ~/.config/hai",
    "src/openjarvis/security/talk_scope.py": "two headers that only narrow a turn",
    "tests/security/test_approval_policy.py": "the old folder stays denied",
    "tests/security/test_approval_gate.py": "the old folder stays denied",
    "tests/server/test_policy_decide.py": "the same; omp-hai is a cockpit tab id",
    "tests/server/test_routes.py": "the old limits hold, the old talk name does not",
    "src/openjarvis/server/approval_routes.py": "a cockpit tmux session, hai-<tab>",
    # Renaming these would reset what a person set on their device.
    f"{ANDROID}/KeepAliveService.kt": "installed notification channel ids",
    "frontend/src/lib/reviews.ts": "localStorage key of a saved name",
}


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    return [p for p in out.decode().split("\0") if p]


def _says_old_name(path: str) -> bool:
    if OLD.search(path):
        return True
    try:
        text = (ROOT / path).read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
        return False
    # a lockfile's integrity hash can spell `hai` by chance
    lines = (line for line in text.splitlines() if '"integrity"' not in line)
    return any(OLD.search(line) for line in lines)


def test_no_tracked_file_says_the_old_name():
    files = _tracked()
    assert len(files) > 1000
    found = sorted(p for p in files if _says_old_name(p))
    assert found
    assert [p for p in found if p not in ALLOWED] == []


def test_every_allowed_file_still_says_it():
    stale = [p for p in ALLOWED if not _says_old_name(p)]
    assert stale == []
