#!/usr/bin/env bash
# Builds the unsigned Linux x86_64 guest app (AppImage and .deb) on Linux, configured like
# scripts/windows/build-installer.sh: same environment variables, same bundled engine
# (engine/ with a .engine-bundle stamp), abi3 wheel (wheels/) and pinned uv (bin/uv).
# Tauri puts those resources in <prefix>/lib/OpenJarvis, which the app's bundle_dir() finds.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_ENGINE_REPO   git URL of the engine, pinned into the app   (required)
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port         (required)
#   OPENJARVIS_GUEST_MODEL   model name the door serves                  (required)
#   OPENJARVIS_APP_VERSION   bundle version                              (required)
#   OPENJARVIS_ENGINE_BRANCH engine branch to bundle                     (default: guest)
#   OPENJARVIS_UV_VERSION    uv to bundle                                (default: 0.13.1)
# Gmail sign-in: see the Windows script (~/.config/hai/google-client.json is embedded by build.rs).
set -euo pipefail
: "${OPENJARVIS_ENGINE_REPO:?set OPENJARVIS_ENGINE_REPO}"
: "${OPENJARVIS_GUEST_DOOR:?set OPENJARVIS_GUEST_DOOR}"
: "${OPENJARVIS_GUEST_MODEL:?set OPENJARVIS_GUEST_MODEL}"
: "${OPENJARVIS_APP_VERSION:?set OPENJARVIS_APP_VERSION}"
export OPENJARVIS_ENGINE_BRANCH="${OPENJARVIS_ENGINE_BRANCH:-guest}"
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"

# System packages Tauri links against (the list .github/workflows/desktop.yml installs).
# No sudo here: name what is missing and stop.
missing_pc=()
for p in webkit2gtk-4.1 gtk+-3.0 librsvg-2.0 libxdo dbus-1; do
  pkg-config --exists "$p" 2>/dev/null || missing_pc+=("$p")
done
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
  src pyproject.toml uv.lock README.md LICENSE scripts/install deploy/windows | tar -x -C "$engine"
git -C "$root" rev-parse "$OPENJARVIS_ENGINE_BRANCH" > "$engine/.engine-bundle"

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

config="$(printf '{"version":"%s","bundle":{"createUpdaterArtifacts":false,"resources":{"%s":"wheels/%s","%s":"engine","%s":"bin/uv"}},"plugins":{"updater":{"active":false}}}' \
  "$OPENJARVIS_APP_VERSION" "$wheel" "$(basename "$wheel")" "$engine" "$uv_dir/uv")"

cd "$root/frontend"
[ -d node_modules ] || npm ci
# NO_STRIP: linuxdeploy's own strip is known to fail on newer toolchains (.relr.dyn); this build did not test without it.
NO_STRIP=1 npx tauri build --bundles appimage deb --config "$config"
if [ -e dist/sw.js ] || grep -q registerSW dist/index.html; then
  echo "FAIL: the app's frontend ships a service worker (vite.config.ts VitePWA disable)" >&2
  exit 1
fi
ls -l "$root"/frontend/src-tauri/target/release/bundle/appimage/*.AppImage "$root"/frontend/src-tauri/target/release/bundle/deb/*.deb
