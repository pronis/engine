#!/usr/bin/env bash
# Cross-builds the unsigned Windows NSIS installer of the guest app on Linux.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_ENGINE_REPO   git URL of the engine, pinned into the app   (required)
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port         (unset = public build)
#   OPENJARVIS_GUEST_MODEL   model name the door serves                  (required with a door)
#   OPENJARVIS_UPDATES_URL   the updater's manifest URL (optional): replaces the door's
#                            latest.json; a public build points it at the project's GitHub release.
#                            TAURI_SIGNING_PRIVATE_KEY_PASSWORD is passed through when set.
# Without a door this is the public build: no door, Gmail client or engine token embedded, the
# person picks a source at first run, and the files the manifest names are in the GitHub release
# app-v<version>.
#   OPENJARVIS_RESEARCH_REPO   git URL or path of pronis-research, bundled so the app on its own
#   OPENJARVIS_RESEARCH_COMMIT runs Pronis research (full 40-hex commit of its main, never a branch;
#                              both unset: no research, a warning, Deep Research keeps the stock agent)
#   OPENJARVIS_ENGINE_BRANCH engine branch to bundle                     (default: guest)
#   OPENJARVIS_APP_VERSION   installer version, above the one installed   (required)
#                            on the laptops: the installer then replaces it as an update
#   OPENJARVIS_UPDATE_KEY    path of the owner's updater private key      (optional)
#                            (`npx tauri signer generate --ci -w <path>`; a password goes in TAURI_SIGNING_PRIVATE_KEY_PASSWORD; the
#                            public key beside it as <path>.pub). With it the app checks
#                            <door>/updates/latest.json and installs a newer version the owner
#                            publishes there; the build signs the installer and puts it and
#                            latest.json in dist/guest-updates. Without it the app never
#                            updates itself.
# No token is needed: the engine source rides in the installer as engine/ beside the exe
# (git archive of the branch plus a .engine-bundle stamp holding its commit), and the app
# copies it on first start instead of cloning, so staff need no git and no repo access.
# Gmail sign-in: if ~/.config/pronis/google-client.json (or $OPENJARVIS_GOOGLE_CLIENT_FILE)
# exists, build.rs embeds its client id and secret; without it Gmail stays unconfigured.
#
# Needs cargo-xwin, clang, lld, llvm, makensis and the rustup target (see build-wheel.sh).
# The prebuilt openjarvis_rust wheel is bundled as wheels/ beside the installed exe, and a
# pinned uv as bin/uv.exe.
set -euo pipefail
: "${OPENJARVIS_ENGINE_REPO:?set OPENJARVIS_ENGINE_REPO}"
if [ -n "${OPENJARVIS_GUEST_DOOR:-}" ]; then
  : "${OPENJARVIS_GUEST_MODEL:?set OPENJARVIS_GUEST_MODEL}"
else
  unset OPENJARVIS_GUEST_DOOR OPENJARVIS_GUEST_MODEL OPENJARVIS_ENGINE_TOKEN
  export OPENJARVIS_GOOGLE_CLIENT_FILE=/nonexistent/no-google-client.json
  export OPENJARVIS_ENGINE_TOKEN_FILE=/nonexistent/no-engine-token
fi
: "${OPENJARVIS_APP_VERSION:?set OPENJARVIS_APP_VERSION}"
# The app reports its version with each shared review (frontend/src/lib/reviews.ts).
export VITE_APP_VERSION="$OPENJARVIS_APP_VERSION"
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
  src pyproject.toml uv.lock README.md LICENSE scripts/install deploy/windows configs/openjarvis/examples | tar -x -C "$engine"
git -C "$root" rev-parse "$OPENJARVIS_ENGINE_BRANCH" > "$engine/.engine-bundle"
# Research for the app on its own, pinned by commit (OPENJARVIS_RESEARCH_REPO / _COMMIT).
"$root/scripts/bundle-research.sh" "$engine"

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

# Ollama runs "a model on this computer" with nothing else installed: its binary and its
# CPU and Vulkan runners (lib/ollama), as frontend/src-tauri/scripts/download-ollama.sh stages them.
"$root/frontend/src-tauri/scripts/download-ollama.sh" x86_64-pc-windows-msvc >&2
ollama="$root/frontend/src-tauri/binaries/ollama-runtime-x86_64-pc-windows-msvc"

# Without a key the updater is off: the engine-repo pin drops the plugin and nothing is signed.
# With one it is on, pointed only at the door and trusting only the owner's key, never
# upstream's endpoint or key. The key is passed by path; it never enters the environment.
updates=""
if [ -n "${OPENJARVIS_UPDATE_KEY:-}" ]; then
  [ -f "$OPENJARVIS_UPDATE_KEY" ] && [ -f "$OPENJARVIS_UPDATE_KEY.pub" ] || {
    echo "FAIL: OPENJARVIS_UPDATE_KEY needs the key file and its .pub beside it" >&2
    exit 1
  }
  updates="$(python3 "$root/scripts/guest-updates.py" endpoint "${OPENJARVIS_GUEST_DOOR:-}" "${OPENJARVIS_UPDATES_URL:-}")"
  export OPENJARVIS_GUEST_UPDATES=1
  export TAURI_SIGNING_PRIVATE_KEY="$OPENJARVIS_UPDATE_KEY"
  export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD-}"
fi
config="$(python3 "$root/scripts/guest-updates.py" config "$OPENJARVIS_APP_VERSION" "$updates" \
  "${OPENJARVIS_UPDATE_KEY:-}" "$wheel=wheels/$(basename "$wheel")" "$engine=engine" "$uv_dir/uv.exe=bin/uv.exe" "$ollama/lib=lib")"
# Tauri installs the sidecar binaries/ollama-<triple>.exe as ollama.exe beside the app, its runners at lib/ollama.
config="$(python3 -c 'import json,sys; c=json.loads(sys.argv[1]); c["bundle"]["externalBin"]=["binaries/ollama"]; print(json.dumps(c))' "$config")"

cd "$root/frontend"
[ -d node_modules ] || npm ci
npx tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis --config "$config"
# A service worker in the app kept the previous version's interface after an update.
if [ -e dist/sw.js ] || grep -q registerSW dist/index.html; then
  echo "FAIL: the app's frontend ships a service worker (vite.config.ts VitePWA disable)" >&2
  exit 1
fi
nsis="$root/frontend/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis"
exe="$nsis/Pronis_${OPENJARVIS_APP_VERSION}_x64-setup.exe"
if [ -n "$updates" ]; then
  # What the app reads at <door>/updates/latest.json; publishing is copying dist/guest-updates
  # into the door's updates folder (docs/desktop-auto-update.md).
  python3 "$root/scripts/guest-updates.py" manifest "$OPENJARVIS_APP_VERSION" \
    "${OPENJARVIS_GUEST_DOOR:-}" windows-x86_64 "$exe" "$root/dist/guest-updates"
  ls -l "$root/dist/guest-updates"
fi
ls -l "$exe"
