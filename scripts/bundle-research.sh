#!/usr/bin/env bash
# Copies pronis-research's package into an engine bundle, pinned by commit, so the app on its
# own can import `research.plugin` (Deep Research with the person's own model, as a friend's
# box lends it). Both installer scripts call it with their engine folder.
#
# Usage: scripts/bundle-research.sh <engine-bundle-dir>
#   OPENJARVIS_RESEARCH_REPO    git URL or local path of pronis-research  (required with a commit)
#   OPENJARVIS_RESEARCH_COMMIT  the full 40-hex commit to bundle; never a branch (unset: the
#                               installer carries no research, warns, and Deep Research keeps
#                               the stock local agent)
# The commit must belong to the research repo's main (a branch-only commit is refused).
# Lands in <engine>/vendor/research/ (the package, `research/`, with LICENSE, NOTICE and a
# .research-commit stamp) and prints that path as its last line;
# the app puts that folder on the research subprocess's PYTHONPATH. trafilatura, its one
# dependency the engine lacks, comes from the engine's `research` extra, which the app syncs.
set -euo pipefail
engine="${1:?usage: bundle-research.sh <engine-bundle-dir>}"
commit="${OPENJARVIS_RESEARCH_COMMIT:-}"
if [ -z "$commit" ]; then
  echo "WARNING: OPENJARVIS_RESEARCH_COMMIT unset: this installer carries no research" >&2
  exit 0
fi
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || { echo "FAIL: OPENJARVIS_RESEARCH_COMMIT must be a full 40-hex commit, not a branch or tag" >&2; exit 1; }
: "${OPENJARVIS_RESEARCH_REPO:?set OPENJARVIS_RESEARCH_REPO}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git init -q "$work/r"  # scratch fetch target, not a project repo
# Only what the research repo's main already holds ships: the history of main, then the check.
git -C "$work/r" fetch -q "$OPENJARVIS_RESEARCH_REPO" refs/heads/main
main_head="$(git -C "$work/r" rev-parse FETCH_HEAD)"
git -C "$work/r" cat-file -e "$commit^{commit}" 2>/dev/null \
  && git -C "$work/r" merge-base --is-ancestor "$commit" "$main_head" \
  || { echo "FAIL: $commit is not a commit of the research repo's main" >&2; exit 1; }
rm -rf "$engine/vendor/research"
mkdir -p "$engine/vendor/research"
git -C "$work/r" archive "$commit" src/research | tar -x -C "$engine/vendor/research" --strip-components=1
# Apache 2.0 section 4: the licence and notice travel with the copy.
git -C "$work/r" archive "$commit" LICENSE NOTICE | tar -x -C "$engine/vendor/research"
[ -f "$engine/vendor/research/research/plugin.py" ] || { echo "FAIL: research/plugin.py missing from the bundle" >&2; exit 1; }
# research reads its display name from <root>/NAME; the app sets PRONIS_RESEARCH_ROOT to this folder.
echo "Pronis" > "$engine/vendor/research/NAME"
echo "$commit" > "$engine/vendor/research/.research-commit"
echo "research $commit vendored at $engine/vendor/research"
