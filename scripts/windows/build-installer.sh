#!/usr/bin/env bash
# Cross-builds the unsigned Windows NSIS installer of the guest app on Linux.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_ENGINE_REPO   git URL of the engine, pinned into the app   (required)
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port         (required)
#   OPENJARVIS_GUEST_MODEL   model name the door serves                  (required)
#   OPENJARVIS_ENGINE_BRANCH engine branch to bundle                     (default: guest)
#   OPENJARVIS_APP_VERSION   installer version, above the one installed   (required)
#                            on the laptops: the installer then replaces it as an update
# No token is needed: the engine source rides in the installer as engine/ beside the exe
# (git archive of the branch plus a .engine-bundle stamp holding its commit), and the app
# copies it on first start instead of cloning, so staff need no git and no repo access.
# Gmail sign-in: if ~/.config/hai/google-client.json (or $OPENJARVIS_GOOGLE_CLIENT_FILE)
# exists, build.rs embeds its client id and secret; without it Gmail stays unconfigured.
#
# Needs cargo-xwin, clang, lld, llvm, makensis and the rustup target (see build-wheel.sh).
# The prebuilt openjarvis_rust wheel is bundled as wheels/ beside the installed exe, and a
# pinned uv as bin/uv.exe.
set -euo pipefail
: "${OPENJARVIS_ENGINE_REPO:?set OPENJARVIS_ENGINE_REPO}"
: "${OPENJARVIS_GUEST_DOOR:?set OPENJARVIS_GUEST_DOOR}"
: "${OPENJARVIS_GUEST_MODEL:?set OPENJARVIS_GUEST_MODEL}"
: "${OPENJARVIS_APP_VERSION:?set OPENJARVIS_APP_VERSION}"
export OPENJARVIS_ENGINE_BRANCH="${OPENJARVIS_ENGINE_BRANCH:-guest}"
export PATH="$HOME/.cargo/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"
wheels="$root/dist/windows-wheel"

"$root/scripts/windows/build-wheel.sh" "$wheels" >/dev/null
wheel="$(ls -t "$wheels"/openjarvis_rust-*-abi3-win_amd64.whl | head -1)"

# Only what the engine builds from: pyproject's readme and force-include paths, plus the lock.
engine="$root/dist/windows-engine"
rm -rf "$engine"
mkdir -p "$engine"
git -C "$root" archive "$OPENJARVIS_ENGINE_BRANCH" \
  src pyproject.toml uv.lock README.md LICENSE scripts/install deploy/windows | tar -x -C "$engine"
git -C "$root" rev-parse "$OPENJARVIS_ENGINE_BRANCH" > "$engine/.engine-bundle"

# uv installs the engine on first start. It rides in the installer as bin/uv.exe so a
# laptop that ran only this installer needs nothing else. Same pin as setup-guest.ps1;
# the release's own .sha256 is checked before the binary is bundled.
uv_version="${OPENJARVIS_UV_VERSION:-0.13.1}"
uv_dir="$root/dist/windows-uv/$uv_version"
if [ ! -f "$uv_dir/uv.exe" ]; then
  rm -rf "$uv_dir" && mkdir -p "$uv_dir"
  base="https://github.com/astral-sh/uv/releases/download/$uv_version/uv-x86_64-pc-windows-msvc.zip"
  curl -fsSL -o "$uv_dir/uv.zip" "$base"
  want="$(curl -fsSL "$base.sha256" | cut -d' ' -f1)"
  echo "$want  $uv_dir/uv.zip" | sha256sum -c --quiet
  python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract("uv.exe", sys.argv[2])' "$uv_dir/uv.zip" "$uv_dir"
  rm "$uv_dir/uv.zip"
fi

# Updater off: the engine-repo pin already drops the plugin; this also stops artifact signing.
config="$(printf '{"version":"%s","bundle":{"createUpdaterArtifacts":false,"resources":{"%s":"wheels/%s","%s":"engine","%s":"bin/uv.exe"}},"plugins":{"updater":{"active":false}}}' \
  "$OPENJARVIS_APP_VERSION" "$wheel" "$(basename "$wheel")" "$engine" "$uv_dir/uv.exe")"

cd "$root/frontend"
npx tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis --config "$config"
# A service worker in the app kept the previous version's interface after an update.
if [ -e dist/sw.js ] || grep -q registerSW dist/index.html; then
  echo "FAIL: the app's frontend ships a service worker (vite.config.ts VitePWA disable)" >&2
  exit 1
fi
ls -l "$root"/frontend/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/*-setup.exe
