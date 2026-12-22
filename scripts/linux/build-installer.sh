#!/usr/bin/env bash
# Builds the unsigned Linux x86_64 app (AppImage and .deb) on Linux, configured like
# scripts/windows/build-installer.sh: same environment variables, same bundled engine
# (engine/ with a .engine-bundle stamp), abi3 wheel (wheels/) and pinned uv (bin/uv).
# Tauri puts those resources in <prefix>/lib/Pronis, which the app's bundle_dir() finds.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_ENGINE_REPO   git URL of the engine, pinned into the app   (required)
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port         (guest build; unset = plain build)
#   OPENJARVIS_GUEST_MODEL   model name the door serves                  (required with a door)
#   OPENJARVIS_APP_VERSION   bundle version                              (required)
#   OPENJARVIS_RESEARCH_REPO   git URL or path of pronis-research, bundled so the app on its own
#   OPENJARVIS_RESEARCH_COMMIT runs Pronis research (full 40-hex commit of its main, never a branch;
#                              both unset: no research, a warning, Deep Research keeps the stock agent)
#   OPENJARVIS_ENGINE_BRANCH engine branch to bundle                     (default: guest)
#   OPENJARVIS_UV_VERSION    uv to bundle                                (default: 0.13.1)
#   OPENJARVIS_UPDATE_KEY    the owner's updater key, as in the Windows script (optional): the
#                            AppImage then updates itself from the door, and it joins the
#                            same dist/guest-updates/latest.json, as does the .deb (`linux-x86_64-deb`).
#
# Without OPENJARVIS_GUEST_DOOR this is the plain (owner) build: no guest door compiled in
# (the app keeps its stock model and tool defaults and attaches to a healthy `jarvis serve` on
# 127.0.0.1:8000, as on a Pronis box), the updater off with no endpoint at all (the stock one
# would replace this build with the upstream app), and neither the Gmail client nor an engine
# read token embedded, since the AppImage is meant to be published. Engine, wheel and uv are
# bundled as in the guest build, so it also runs on a box without a gateway. A set
# OPENJARVIS_UPDATE_KEY is ignored there.
# Public build: no OPENJARVIS_GUEST_DOOR but OPENJARVIS_UPDATES_URL set (the project's GitHub
# latest.json). Like the plain build it embeds no door, Gmail client or engine token; the person
# picks a source at first run, and with OPENJARVIS_UPDATE_KEY the app updates from that URL.
# TAURI_SIGNING_PRIVATE_KEY_PASSWORD is passed through when set (empty otherwise).
# Gmail sign-in (guest build): see the Windows script (~/.config/pronis/google-client.json is embedded by build.rs).
set -euo pipefail
: "${OPENJARVIS_ENGINE_REPO:?set OPENJARVIS_ENGINE_REPO}"
if [ -n "${OPENJARVIS_GUEST_DOOR:-}" ]; then
  : "${OPENJARVIS_GUEST_MODEL:?set OPENJARVIS_GUEST_MODEL}"
else
  # Plain or public build: nothing guest-specific or secret reaches rustc (lib.rs and build.rs read these).
  unset OPENJARVIS_GUEST_DOOR OPENJARVIS_GUEST_MODEL OPENJARVIS_ENGINE_TOKEN
  [ -n "${OPENJARVIS_UPDATES_URL:-}" ] || unset OPENJARVIS_UPDATE_KEY
  export OPENJARVIS_GOOGLE_CLIENT_FILE=/nonexistent/no-google-client.json
  export OPENJARVIS_ENGINE_TOKEN_FILE=/nonexistent/no-engine-token
fi
: "${OPENJARVIS_APP_VERSION:?set OPENJARVIS_APP_VERSION}"
# The app reports its version with each shared review (frontend/src/lib/reviews.ts).
export VITE_APP_VERSION="$OPENJARVIS_APP_VERSION"
export OPENJARVIS_ENGINE_BRANCH="${OPENJARVIS_ENGINE_BRANCH:-guest}"
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"

# System packages Tauri links against (the list .github/workflows/desktop.yml installs).
# No sudo here: name what is missing and stop.
missing_pc=()
for p in webkit2gtk-4.1 gtk+-3.0 librsvg-2.0 dbus-1; do
  pkg-config --exists "$p" 2>/dev/null || missing_pc+=("$p")
done
# Debian's libxdo-dev ships no .pc file; the header is what it installs everywhere.
pkg-config --exists libxdo 2>/dev/null || [ -e /usr/include/xdo.h ] || missing_pc+=(libxdo)
pkg-config --exists ayatana-appindicator3-0.1 2>/dev/null || pkg-config --exists appindicator3-0.1 2>/dev/null \
  || missing_pc+=(appindicator)
missing_bin=()
for b in cargo pkg-config curl tar unzip npx; do command -v "$b" >/dev/null || missing_bin+=("$b"); done
if [ ${#missing_pc[@]} -gt 0 ] || [ ${#missing_bin[@]} -gt 0 ]; then
  echo "WARNING: missing build requirements: ${missing_pc[*]} ${missing_bin[*]}" >&2
  echo "  Arch:   sudo pacman -S --needed webkit2gtk-4.1 gtk3 librsvg libayatana-appindicator xdotool dbus pkgconf curl unzip nodejs npm rust" >&2
  echo "  Debian: sudo apt-get install -y libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libdbus-1-dev patchelf pkg-config curl unzip npm" >&2
  exit 1
fi

wheels="$root/dist/linux-wheel"
"$root/scripts/linux/build-wheel.sh" "$wheels" >/dev/null
wheel="$(ls -t "$wheels"/openjarvis_rust-*-abi3-linux_x86_64.whl | head -1)"

# Same file list as the Windows bundle: pyproject force-includes deploy/windows even here.
engine="$root/dist/linux-engine"
rm -rf "$engine"
mkdir -p "$engine"
git -C "$root" archive "$OPENJARVIS_ENGINE_BRANCH" \
  src pyproject.toml uv.lock README.md LICENSE scripts/install deploy/windows configs/openjarvis/examples | tar -x -C "$engine"
git -C "$root" rev-parse "$OPENJARVIS_ENGINE_BRANCH" > "$engine/.engine-bundle"
# Research for the app on its own, pinned by commit (OPENJARVIS_RESEARCH_REPO / _COMMIT).
"$root/scripts/bundle-research.sh" "$engine"

# Same pin as the Windows build; the release's own .sha256 is checked before bundling.
uv_version="${OPENJARVIS_UV_VERSION:-0.13.1}"
uv_dir="$root/dist/linux-uv/$uv_version"
if [ ! -f "$uv_dir/uv" ]; then
  rm -rf "$uv_dir" && mkdir -p "$uv_dir"
  base="https://github.com/astral-sh/uv/releases/download/$uv_version/uv-x86_64-unknown-linux-gnu.tar.gz"
  curl -fsSL -o "$uv_dir/uv.tar.gz" "$base"
  want="$(curl -fsSL "$base.sha256" | cut -d' ' -f1)"
  echo "$want  $uv_dir/uv.tar.gz" | sha256sum -c --quiet
  tar -xzf "$uv_dir/uv.tar.gz" -C "$uv_dir" --strip-components=1 uv-x86_64-unknown-linux-gnu/uv
  rm "$uv_dir/uv.tar.gz"
fi

# Ollama runs "a model on this computer" with nothing else installed: its binary and its
# CPU and Vulkan runners (lib/ollama), as frontend/src-tauri/scripts/download-ollama.sh stages them.
"$root/frontend/src-tauri/scripts/download-ollama.sh" x86_64-unknown-linux-gnu >&2
ollama="$root/frontend/src-tauri/binaries/ollama-runtime-x86_64-unknown-linux-gnu"

# The updater as in the Windows script: off without a key, the door and the owner's key with one.
updates=""
if [ -n "${OPENJARVIS_UPDATE_KEY:-}" ]; then  # never set in a plain build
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
  "${OPENJARVIS_UPDATE_KEY:-}" "$wheel=wheels/$(basename "$wheel")" "$engine=engine" "$uv_dir/uv=bin/uv" "$ollama=ollama")"
if [ -z "${OPENJARVIS_GUEST_DOOR:-}" ] && [ -z "$updates" ]; then
  # `active: false` alone leaves tauri.conf.json's upstream endpoint in the embedded config.
  config="$(python3 -c 'import json,sys; c=json.loads(sys.argv[1]); c["plugins"]["updater"]={"active": False, "endpoints": [], "pubkey": ""}; print(json.dumps(c))' "$config")"
fi

cd "$root/frontend"
[ -d node_modules ] || npm ci
# NO_STRIP: linuxdeploy's own strip is known to fail on newer toolchains (.relr.dyn); this build did not test without it.
# linuxdeploy resolves every ELF in the AppDir, Ollama's runners included: they find each other
# through $ORIGIN/.., which it does not read, so their folder goes on its library path.
LD_LIBRARY_PATH="$ollama/lib/ollama${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  NO_STRIP=1 npx tauri build --bundles appimage deb --config "$config"
if [ -e dist/sw.js ] || grep -q registerSW dist/index.html; then
  echo "FAIL: the app's frontend ships a service worker (vite.config.ts VitePWA disable)" >&2
  exit 1
fi
if [ -n "$updates" ]; then
  appimage="$(ls -t "$root"/frontend/src-tauri/target/release/bundle/appimage/*_"$OPENJARVIS_APP_VERSION"_*.AppImage | head -1)"
  python3 "$root/scripts/guest-updates.py" manifest "$OPENJARVIS_APP_VERSION" \
    "${OPENJARVIS_GUEST_DOOR:-}" linux-x86_64 "$appimage" "$root/dist/guest-updates"
  # A .deb install asks the updater for `linux-x86_64-deb` first; without it, it would take the AppImage.
  deb="$(ls -t "$root"/frontend/src-tauri/target/release/bundle/deb/*_"$OPENJARVIS_APP_VERSION"_*.deb | head -1)"
  python3 "$root/scripts/guest-updates.py" manifest "$OPENJARVIS_APP_VERSION" \
    "${OPENJARVIS_GUEST_DOOR:-}" linux-x86_64-deb "$deb" "$root/dist/guest-updates"
fi
ls -l "$root"/frontend/src-tauri/target/release/bundle/appimage/*.AppImage "$root"/frontend/src-tauri/target/release/bundle/deb/*.deb
