#!/usr/bin/env bash
# Builds shade-press.apk (Press.java: presses a notification button by accessibility node) with the
# Android SDK alone: javac, d8, aapt2, apksigner, no Gradle. Signed with the debug keystore.
# Usage: JAVA_HOME=<jdk 17+> ANDROID_HOME=<sdk> bash build.sh [out.apk]   then adb install -r <out.apk>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/shade-press.apk}"
sdk="${ANDROID_HOME:?set ANDROID_HOME}"
tools="$(ls -d "$sdk"/build-tools/* | sort -V | tail -1)"
jar="$(ls -d "$sdk"/platforms/android-* | sort -V | tail -1)/android.jar"
java="${JAVA_HOME:+$JAVA_HOME/bin/}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
"${java}javac" -source 11 -target 11 -nowarn -classpath "$jar" -d "$work/classes" "$here"/src/pronis/shadepress/*.java 2>&1 | grep -v "bootstrap class path" || true
"$tools/d8" --min-api 28 --lib "$jar" --output "$work" $(find "$work/classes" -name '*.class')
"$tools/aapt2" link -o "$work/base.apk" -I "$jar" --manifest "$here/AndroidManifest.xml"
(cd "$work" && zip -q base.apk classes.dex)
"$tools/zipalign" -f 4 "$work/base.apk" "$work/aligned.apk"
"$tools/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android --out "$out" "$work/aligned.apk"
echo "$out"
