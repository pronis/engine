#!/usr/bin/env bash
# Cross-builds the unsigned Windows NSIS installer of the guest app on Linux.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_ENGINE_REPO   git URL of the engine, pinned into the app   (required)
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port         (required)
#   OPENJARVIS_GUEST_MODEL   model name the door serves                  (required)
#   OPENJARVIS_ENGINE_BRANCH engine branch to bundle                     (default: guest)
# No token is needed: the engine source rides in the installer as engine/ beside the exe
# (git archive of the branch plus a .engine-bundle stamp holding its commit), and the app
# copies it on first start instead of cloning, so staff need no git and no repo access.
# Gmail sign-in: if ~/.config/hai/google-client.json (or $OPENJARVIS_GOOGLE_CLIENT_FILE)
# exists, build.rs embeds its client id and secret; without it Gmail stays unconfigured.
#
# Needs cargo-xwin, clang, lld, llvm, makensis and the rustup target (see build-wheel.sh).
# The prebuilt openjarvis_rust wheel is bundled as wheels/ beside the installed exe.
set -euo pipefail
: "${OPENJARVIS_ENGINE_REPO:?set OPENJARVIS_ENGINE_REPO}"
: "${OPENJARVIS_GUEST_DOOR:?set OPENJARVIS_GUEST_DOOR}"
: "${OPENJARVIS_GUEST_MODEL:?set OPENJARVIS_GUEST_MODEL}"
export OPENJARVIS_ENGINE_BRANCH="${OPENJARVIS_ENGINE_BRANCH:-guest}"
export PATH="$HOME/.cargo/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"
wheels="$root/dist/windows-wheel"

"$root/scripts/windows/build-wheel.sh" "$wheels" >/dev/null
wheel="$(ls -t "$wheels"/openjarvis_rust-*-win_amd64.whl | head -1)"

# Only what the engine builds from: pyproject's readme and force-include paths, plus the lock.
engine="$root/dist/windows-engine"
rm -rf "$engine"
mkdir -p "$engine"
git -C "$root" archive "$OPENJARVIS_ENGINE_BRANCH" \
  src pyproject.toml uv.lock README.md LICENSE scripts/install deploy/windows | tar -x -C "$engine"
git -C "$root" rev-parse "$OPENJARVIS_ENGINE_BRANCH" > "$engine/.engine-bundle"

# Updater off: the engine-repo pin already drops the plugin; this also stops artifact signing.
config="$(printf '{"bundle":{"createUpdaterArtifacts":false,"resources":{"%s":"wheels/%s","%s":"engine"}},"plugins":{"updater":{"active":false}}}' \
  "$wheel" "$(basename "$wheel")" "$engine")"

cd "$root/frontend"
npx tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis --config "$config"
ls -l "$root"/frontend/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/*-setup.exe
