#!/usr/bin/env bash
# Builds the Android app (arm64 APK): the staff frontend in a Tauri webview, its agent running
# on the owner's box behind the door (<door>/agent/...), exactly as the web build against a
# remote `jarvis serve`. No local engine. Crate: frontend/src-tauri-android.
#
# Build-time settings come from the environment (nothing is tracked):
#   OPENJARVIS_GUEST_DOOR    the owner's door, https://host:port   (unset = public build: the app asks for
#                            the door at first run and, with VITE_UPDATES=github, updates from GitHub)
#   OPENJARVIS_APP_VERSION   app version, x.y.z                    (optional, default: the crate's)
#                            Tauri derives versionCode = x*1000000 + y*1000 + z from it, so it must rise
#                            for Android to accept the APK over the installed app; the app compares it
#                            with the door's android.json (publish: guest-updates.py android).
#   OPENJARVIS_FULL_APP=1    the owner's full app instead of the simplified staff one (optional)
#   OPENJARVIS_TEST_APP=1    a debug build named com.openjarvis.staff.test, to try beside the installed app (optional)
#   ANDROID_HOME / NDK_HOME  SDK and NDK                           (default: ~/Android/Sdk, newest ndk)
#   ANDROID_KEYSTORE_FILE    release keystore path (optional): with it (and ANDROID_KEYSTORE_PASSWORD,
#                            ANDROID_KEY_ALIAS, ANDROID_KEY_PASSWORD, read by gen/android/app/build.gradle.kts)
#                            a release APK signed with that key is built; without it a debug APK signed
#                            with the Android debug keystore, which cannot update an app signed with another key.
set -euo pipefail
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
export NDK_HOME="${NDK_HOME:-$(ls -d "$ANDROID_HOME"/ndk/* 2>/dev/null | sort -V | tail -1)}"
[ -d "$ANDROID_HOME" ] && [ -d "$NDK_HOME" ] || { echo "FAIL: Android SDK/NDK not found (ANDROID_HOME, NDK_HOME)" >&2; exit 1; }
# Gradle/AGP rejects the newest JDKs and a JRE: JAVA_HOME must be a JDK 17 or 21 (with javac).
if [ -z "${JAVA_HOME:-}" ]; then
  for j in /usr/lib/jvm/java-21-* /usr/lib/jvm/java-17-*; do [ -x "$j/bin/javac" ] && JAVA_HOME="$j" && break; done
fi
[ -x "${JAVA_HOME:-/nonexistent}/bin/javac" ] || { echo "FAIL: set JAVA_HOME to a JDK 17 or 21 (with javac)" >&2; exit 1; }
export JAVA_HOME
rustup target list --installed 2>/dev/null | grep aarch64-linux-android >/dev/null \
  || { echo "FAIL: rustup target add aarch64-linux-android" >&2; exit 1; }

cd "$root/frontend"
version="${OPENJARVIS_APP_VERSION:-$(python3 -c 'import json;print(json.load(open("src-tauri-android/tauri.conf.json"))["version"])')}"
[[ "$version" =~ ^[0-9]+\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || { echo "FAIL: version '$version' is not x.y.z (minor, patch under 1000)" >&2; exit 1; }
export VITE_APP_VERSION="$version"
export VITE_REMOTE_AGENT=1
export VITE_GUEST_MODE="${OPENJARVIS_FULL_APP:+0}"
if [ -n "${OPENJARVIS_GUEST_DOOR:-}" ]; then
  export VITE_API_URL="${OPENJARVIS_GUEST_DOOR%/}/agent"
else
  unset VITE_API_URL
fi
export TAURI_APP_PATH=src-tauri-android
cd "$root/frontend"
[ -d node_modules ] || npm ci
# Packaging over a previous APK left it 251 MB for 137 MB of entries (1.0.13, 1.0.17); a fresh one is 129 MB.
rm -f "$root"/frontend/src-tauri-android/gen/android/app/build/outputs/apk/*/*/*.apk
args=(--apk --target aarch64 --config "{\"version\":\"$version\"}")
if [ -n "${ANDROID_KEYSTORE_FILE:-}" ]; then
  : "${ANDROID_KEYSTORE_PASSWORD:?}" "${ANDROID_KEY_ALIAS:?}" "${ANDROID_KEY_PASSWORD:?}"
  [ -f "$ANDROID_KEYSTORE_FILE" ] || { echo "FAIL: ANDROID_KEYSTORE_FILE is not a file" >&2; exit 1; }
else
  args+=(--debug)
fi
npx tauri android build "${args[@]}"
ls -l "$root"/frontend/src-tauri-android/gen/android/app/build/outputs/apk/*/*/*.apk
