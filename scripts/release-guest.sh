#!/usr/bin/env bash
# Builds every guest app installer for one version, one after another (the builds share
# frontend/dist): Linux (AppImage + .deb), Windows (NSIS), Android (APK). Publishing stays a
# separate, checked step (copying dist/guest-updates into the door's updates folder).
#
#   OPENJARVIS_APP_VERSION=1.0.19 OPENJARVIS_GUEST_DOOR=https://host:port \
#   OPENJARVIS_GUEST_MODEL=<model> OPENJARVIS_ENGINE_REPO=<git url> \
#   OPENJARVIS_UPDATE_KEY=<key path> [JAVA_HOME=<jdk 17/21>] scripts/release-guest.sh
#
# The frontend is built from the working tree, so the tree must be clean (a peer's half-done
# edits once rode into a release); the engine is bundled from the committed
# OPENJARVIS_ENGINE_BRANCH (default evolve: `guest` once lagged and nearly shipped an old engine).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
: "${OPENJARVIS_APP_VERSION:?}" "${OPENJARVIS_GUEST_DOOR:?}" "${OPENJARVIS_GUEST_MODEL:?}" "${OPENJARVIS_ENGINE_REPO:?}"
export OPENJARVIS_ENGINE_BRANCH="${OPENJARVIS_ENGINE_BRANCH:-evolve}"
dirty() { git -C "$root" status --porcelain -- frontend/src frontend/src-tauri/src frontend/src-tauri-android/src; }
if [ -n "$(dirty)" ]; then echo "FAIL: uncommitted app or engine source:" >&2; dirty >&2; exit 1; fi
echo "== linux $(date +%T)"; "$root/scripts/linux/build-installer.sh"
echo "== windows $(date +%T)"; "$root/scripts/windows/build-installer.sh"
echo "== android $(date +%T)"; "$root/scripts/android/build-apk.sh"
if [ -n "$(dirty)" ]; then echo "FAIL: the source changed during the build; discard and rebuild:" >&2; dirty >&2; exit 1; fi
echo "== done $(date +%T) at $(git -C "$root" rev-parse --short HEAD)"
