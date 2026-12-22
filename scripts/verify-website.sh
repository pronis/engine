#!/bin/bash
# verify-website.sh — check that the files a website gets from you are exactly one commit's build.
#
#   scripts/verify-website.sh <site-url> [cookie]
#
# The site (an instance of the Pronis engine's web frontend) publishes the commit it was built from
# in <site-url>/build.json. This script fetches that file, checks the commit out into a temporary
# folder, builds the website from it the way the site's own build does, then downloads every file
# that build contains from <site-url> and compares each one by sha256. It prints each file that
# differs and ends with one line: MATCH or DIFFERENT (exit 0 / 1; 2 when it could not run).
#
# What a MATCH proves: the page your browser runs is that public commit, unmodified. It does not
# prove what the server does with your data; the person running the server controls it.
#
# Needs: git, node >= 22.22 (an older npm is replaced by npx for the build), curl, sha256sum (or shasum), and network access to
# the site and to the engine's repository.
#
# The cookie never appears on a command line: it is handed to curl on stdin (curl -K -), so it
# does not show in the process list. A cookie with a line break is refused (exit 2). The comparison covers the files of the rebuild only; a file
# the site serves that the rebuild lacks is not listed (the site has no file listing), so MATCH
# says "every file of this commit's build is on the site unchanged", not "the site holds nothing else".
#
# Settings
#   <site-url>            The site's address without a path, e.g. https://example.org. The website is
#                         built with VITE_API_URL=<site-url>/agent, so it must be the same address the
#                         site's own build was given; a different one makes every script file differ.
#   [cookie] or $PRONIS_SITE_COOKIE
#                         A site behind Google sign-in answers 302 to anyone not signed in, static files
#                         included. Sign in with your browser, then copy the value of the cookie named
#                         _oauth2_proxy (browser developer tools, Storage / Cookies) and pass it here. If the
#                         site splits it in several (_oauth2_proxy_0, _oauth2_proxy_1), pass the whole
#                         Cookie header text instead ("_oauth2_proxy_0=...; _oauth2_proxy_1=..."). Prefer the
#                         environment variable: a command-line argument shows in the process list
#                         of your own machine (the script itself never puts the cookie on one).
#                         The cookie is only sent to <site-url>, never written to disk.
#   $PRONIS_ENGINE_REPO   Where to clone the engine from (default https://github.com/pronis/engine.git).
#   $PRONIS_VERIFY_KEEP   Set to 1 to keep the temporary folder (its path is printed) for inspection.
set -eu

SITE="${1:-}"
[ -n "$SITE" ] || { echo "usage: $0 <site-url> [cookie]   (see the comments at the top of this file)" >&2; exit 2; }
SITE="${SITE%/}"
COOKIE="${2:-${PRONIS_SITE_COOKIE:-}}"
REPO="${PRONIS_ENGINE_REPO:-https://github.com/pronis/engine.git}"

fail() { echo "verify-website: $*" >&2; exit 2; }
for tool in git node npm curl; do command -v "$tool" >/dev/null 2>&1 || fail "$tool is required"; done
if command -v sha256sum >/dev/null 2>&1; then SHA="sha256sum"; else SHA="shasum -a 256"; fi

# a newline or CR would end the Cookie header line in curl's config and start another one
NL="$(printf '\nx')"; NL="${NL%x}"; CR="$(printf '\r')"
case "$COOKIE" in *"$NL"*|*"$CR"*) fail "the cookie contains a line break (copy only the cookie's value from the browser)" ;; esac

# a bare value is the _oauth2_proxy cookie; anything with "=" is already a Cookie header
case "$COOKIE" in
  "") COOKIE_HEADER="" ;;
  *=*) COOKIE_HEADER="$COOKIE" ;;
  *) COOKIE_HEADER="_oauth2_proxy=$COOKIE" ;;
esac

WORK="$(mktemp -d)"
cleanup() { [ "${PRONIS_VERIFY_KEEP:-}" = 1 ] && echo "kept: $WORK" || rm -rf "$WORK"; }
trap cleanup EXIT

# percent-encode every byte of a file path except letters, digits and . _ ~ - /, so a name can neither end the URL,
# start a curl glob or carry a quote, backslash, control character or newline into curl's config
urlencode() {
  printf '%s' "$1" | LC_ALL=C od -An -v -tu1 | LC_ALL=C awk '{ for (i = 1; i <= NF; i++) { c = $i
    if ((c >= 48 && c <= 57) || (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c == 45 || c == 46 || c == 95 || c == 126 || c == 47) printf "%c", c
    else printf "%%%02X", c } }'
}
# escape a value for a double-quoted string in curl's config
cfgquote() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

# fetch <path> <file>: prints the HTTP status; a redirect is not followed, it means "sign in first"
# The URL and the cookie go to curl as a config on stdin, so neither shows in `ps`.
fetch() {
  _url="$SITE$(urlencode "$1")"
  {
    printf 'url = "%s"\n' "$(cfgquote "$_url")"
    if [ -n "$COOKIE_HEADER" ]; then
      printf 'header = "Cookie: %s"\n' "$(cfgquote "$COOKIE_HEADER")"
    fi
  } | curl -sS -g --path-as-is -o "$2" -w '%{http_code}' --max-time 60 -K -
}

status="$(fetch /build.json "$WORK/build.json")" || fail "could not reach $SITE"
[ "$status" = 200 ] || fail "$SITE/build.json answered HTTP $status. A site behind Google sign-in needs your session cookie: see the usage text at the top of this script."
COMMIT="$(node -e 'const b=JSON.parse(require("fs").readFileSync(process.argv[1],"utf8"));if(b.dirty)process.exit(3);if(!/^[0-9a-f]{40}$/.test(b.engine_commit))process.exit(4);console.log(b.engine_commit)' "$WORK/build.json")" || {
  case $? in
    3) echo "verify-website: the site was built from a checkout with uncommitted changes, which no one else can rebuild." >&2; echo DIFFERENT; exit 1 ;;
    *) fail "$SITE/build.json is not a build record (it may be a sign-in page: check the cookie)" ;;
  esac
}
echo "site built from engine commit $COMMIT"

git clone --quiet "$REPO" "$WORK/engine" || fail "could not clone $REPO"
git -C "$WORK/engine" checkout --quiet --detach "$COMMIT" || fail "commit $COMMIT is not in $REPO"

# only the settings the site's own build gives; a VITE_ variable of this shell would be baked in
for v in $(env | sed -n 's/^\(VITE_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
# the site's own build runs without a build mode: TAURI_ENV_PLATFORM turns the PWA plugin off and NODE_ENV changes the bundle
unset TAURI_ENV_PLATFORM NODE_ENV
OUT="$WORK/site"
# the frontend's .npmrc is engine-strict and asks for npm >= 11.19; an older one is replaced for this build only
NPM=npm
node -e 'const [a,b]=process.argv[1].split(".").map(Number);process.exit(a>11||(a===11&&b>=19)?0:1)' "$(npm --version)" || NPM="npx -y npm@^11.19.0"
echo "building the website from that commit (npm ci, then vite build; a few minutes)"
(
  cd "$WORK/engine/frontend"
  $NPM ci --no-audit --no-fund >"$WORK/build.log" 2>&1
  env VITE_REMOTE_AGENT=1 "VITE_API_URL=$SITE/agent" "VITE_BUILD_COMMIT=$COMMIT" \
    $NPM run build -- --outDir "$OUT" --emptyOutDir >>"$WORK/build.log" 2>&1
) || { tail -n 30 "$WORK/build.log" >&2; fail "the build failed"; }

total=0; bad=0
cd "$OUT"
# names are NUL-delimited, so no name can be split in two
find . -type f -print0 > "$WORK/files0"
while IFS= read -r -d '' f; do
  f="${f#./}"
  total=$((total + 1))
  case "$f" in *"$NL"*) echo "DIFFERENT  /${f//"$NL"/\\n}  (the file name contains a newline, which a URL cannot carry)"; bad=$((bad + 1)); continue ;; esac
  want="$($SHA < "$f" | cut -d" " -f1)"
  status="$(fetch "/$f" "$WORK/got")" || { echo "DIFFERENT  /$f  (download failed)"; bad=$((bad + 1)); continue; }
  if [ "$status" != 200 ]; then echo "DIFFERENT  /$f  (HTTP $status)"; bad=$((bad + 1)); continue; fi
  got="$($SHA < "$WORK/got" | cut -d" " -f1)"
  [ "$got" = "$want" ] || { echo "DIFFERENT  /$f  (site $got, rebuilt $want)"; bad=$((bad + 1)); }
done < "$WORK/files0"

echo "$total files of the rebuild compared, $bad differ"
if [ "$total" -gt 0 ] && [ "$bad" -eq 0 ]; then echo MATCH; else echo DIFFERENT; exit 1; fi
