#!/usr/bin/env bash
# Makes the two signing keys a public release needs and stores them as secrets on the GitHub repo.
#
# What: generates the desktop updater key pair (Tauri minisign) and the Android release keystore,
# keeps both under ~/.config/pronis/release-keys/ (owner-only), then sets the secrets and the one
# variable .github/workflows/release.yml reads. No key or password is printed.
# Run: bash scripts/release/make-signing-secrets.sh [owner/repo]   (default pronis/engine; needs gh logged in)
# Why: release.yml refuses to tag a release without the Android keys and ships desktop builds that
# cannot update themselves without the updater key. Losing either key later means installed apps can
# no longer update in place: back up the folder this prints.
# Re-running reuses the stored keys (never regenerates them) and sets the secrets again.
set -euo pipefail

REPO="${1:-pronis/engine}"
DIR="${PRONIS_RELEASE_KEYS:-$HOME/.config/pronis/release-keys}"
ALIAS=pronis-release
HERE="$(cd "$(dirname "$0")/../.." && pwd)"

for tool in gh keytool openssl base64; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
gh auth status >/dev/null 2>&1 || { echo "gh is not logged in: run gh auth login first" >&2; exit 1; }

umask 077
mkdir -p "$DIR"
chmod 700 "$DIR"

# Desktop updater key: minisign pair written by the Tauri CLI.
if [ ! -s "$DIR/updater.key" ]; then
  openssl rand -base64 32 | tr -d '\n' > "$DIR/updater.password"
  tauri="$HERE/frontend/node_modules/.bin/tauri"
  [ -x "$tauri" ] || tauri="npx --yes @tauri-apps/cli"
  # shortcut: the CLI takes the password only as an argument, so it is visible in this box's process list for the second it runs.
  $tauri signer generate --ci -w "$DIR/updater.key" -p "$(cat "$DIR/updater.password")" >/dev/null
fi
[ -s "$DIR/updater.key.pub" ] || { echo "no $DIR/updater.key.pub beside the key" >&2; exit 1; }

# Android release keystore. PKCS12 has one password for the store and the key.
if [ ! -s "$DIR/release.jks" ]; then
  openssl rand -base64 32 | tr -d '\n' > "$DIR/android.password"
  keytool -genkeypair -noprompt -keystore "$DIR/release.jks" -storetype PKCS12 \
    -alias "$ALIAS" -keyalg RSA -keysize 4096 -validity 10000 \
    -dname "CN=Pronis release" \
    -storepass:file "$DIR/android.password" -keypass:file "$DIR/android.password" >/dev/null 2>&1
fi

# Values go to gh on stdin, never as arguments.
set_secret() { gh secret set "$1" --repo "$REPO" >/dev/null; echo "  secret $1"; }
echo "Setting on $REPO:"
set_secret TAURI_SIGNING_PRIVATE_KEY          < "$DIR/updater.key"
set_secret TAURI_SIGNING_PRIVATE_KEY_PASSWORD < "$DIR/updater.password"
base64 -w0 "$DIR/release.jks" | set_secret ANDROID_KEYSTORE_BASE64
set_secret ANDROID_KEYSTORE_PASSWORD          < "$DIR/android.password"
printf '%s' "$ALIAS"                    | set_secret ANDROID_KEY_ALIAS
set_secret ANDROID_KEY_PASSWORD               < "$DIR/android.password"
gh variable set TAURI_SIGNING_PUBLIC_KEY --repo "$REPO" < "$DIR/updater.key.pub" >/dev/null
echo "  variable TAURI_SIGNING_PUBLIC_KEY"

cat <<EOF

Keys kept in $DIR
BACK UP THIS FOLDER (a password manager or an encrypted drive). Without release.jks no phone can
update the app in place, and without updater.key no desktop app can: people would have to uninstall.
EOF
