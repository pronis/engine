# Desktop auto-update

The OpenJarvis desktop app ships with [Tauri's updater
plugin](https://v2.tauri.app/plugin/updater/), which checks for new
versions on launch and every 30 minutes. When a newer signed build is
available, the app prompts the user to download and install it.

## How it works

```
on launch / every 30 min
        │
        ▼
GET https://github.com/open-jarvis/OpenJarvis/releases/download/desktop-latest/latest.json
        │
        ▼
Parse manifest: { "version": "X.Y.Z", "platforms": { ... } }
        │
        ▼
If manifest.version > installed_version:
   download signed .dmg / .deb / .msi from manifest.platforms[target].url
   verify against the minisign pubkey baked into the app
   prompt user to install
```

The frontend code lives in
[`frontend/src/components/Desktop/UpdateChecker.tsx`](../frontend/src/components/Desktop/UpdateChecker.tsx);
the Tauri wiring is in
[`frontend/src-tauri/tauri.conf.json`](../frontend/src-tauri/tauri.conf.json)
under `plugins.updater`.

Windows ARM64 releases use an NSIS `arm64-setup.exe` installer, with a separate
`windows-aarch64` updater entry. Windows x64 keeps its `windows-x86_64` entry.
Release verification requires both entries and their matching signature assets,
so an ARM64 app cannot be offered an x64 package by the release manifest.

## How releases reach the update endpoint

The `Desktop Build & Release` GitHub Action
([`.github/workflows/desktop.yml`](../.github/workflows/desktop.yml))
builds signed binaries plus a `latest.json` manifest with the
`tauri-action` step (`includeUpdaterJson: true` generates the manifest
automatically). Where it publishes depends on the trigger.

Three release streams exist:

- **`desktop-latest`** (stable auto-update channel): **this is the
  channel the installed app polls.** It is *not* built directly —
  instead, when a stable `desktop-vX.Y.Z` release is published, the
  `refresh-stable-channel` job copies that release's `latest.json`
  into `desktop-latest`. So the app is only ever offered vetted stable
  builds, and `latest.json` here points at the current `desktop-v*`
  assets.
- **`desktop-vX.Y.Z`** (tagged stable): created when someone pushes a
  `desktop-v*` git tag. The user-facing stable release with full
  installers; also the source of truth the stable channel mirrors.
- **`desktop-edge`** (rolling pre-release): rebuilt on every push to
  `main` (via the `autotag` → `desktop.yml` dispatch) and on manual
  `workflow_dispatch`. Carries the most recent CI build for testers.
  The shipped app does **not** poll this stream, so dev builds never
  auto-install onto stable users.

This split means security and telemetry-policy fixes reach users on
the next **stable** `desktop-v*` tag — cut one to ship an update.
Edge builds are available for anyone who wants to test `main` ahead of
a stable tag, without risking the stable population.

## Signing

Binaries are signed by `tauri-action` using the minisign key pair
referenced via these GitHub Actions secrets:

| Secret | Purpose |
|---|---|
| `TAURI_SIGNING_PRIVATE_KEY` | Private key (PEM-formatted minisign) |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Passphrase for the private key |

pronis/pronis's `.github/workflows/app-release.yml` (the `app-v*` tag build there, which builds the engine commit pinned in its `docs/releases/engine-commit`) also reads the variable `TAURI_SIGNING_PUBLIC_KEY` and the Android secrets `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`. `scripts/release/make-signing-secrets.sh [owner/repo]` (default `pronis/pronis`) makes both keys, keeps them in `~/.config/pronis/release-keys/` and sets all seven with `gh` in the `release` environment, which only `app-v*` tags and `main` may use (it removes any repo-wide copies); back that folder up, since a lost key means installed apps can no longer update in place.

The matching public key is baked into the app at
`tauri.conf.json:plugins.updater.pubkey`. If you ever need to rotate
the key, replace the public key in the JSON file *and* update both
secrets atomically — mismatched keys cause every update download to
fail signature verification with no recovery path other than a manual
reinstall.

## Disabling the updater locally

For frontend development, set `VITE_OPENJARVIS_NO_UPDATER=1` in your
shell before running `npm run tauri dev`. Vite injects any
`VITE_`-prefixed env var into `import.meta.env`, and the
`UpdateChecker.tsx` component honors it to skip the 30-minute poll.

```bash
export VITE_OPENJARVIS_NO_UPDATER=1
npm run tauri dev
```

This is purely a dev escape hatch — it has no effect on production
builds (where `import.meta.env.VITE_OPENJARVIS_NO_UPDATER` will be
`undefined` unless you explicitly set it at build time).

## Verifying a release manually

```bash
# Download the latest manifest and confirm it parses cleanly
curl -fsSL https://github.com/open-jarvis/OpenJarvis/releases/download/desktop-latest/latest.json | jq .

# Fields:
#   version       — semver string, must match the tag (without leading "v")
#   notes         — release notes string
#   pub_date      — RFC3339 timestamp
#   platforms     — map keyed by "<target>-<arch>" e.g. "darwin-aarch64"
#                   each entry has { signature: "...", url: "..." }
```

A 404 on the manifest URL means the most recent desktop CI run
didn't complete or didn't have signing secrets — check the
`Desktop Build & Release` workflow logs.

## Building against a private engine fork

On first launch the app clones the engine into its data directory. Three
compile-time settings (`option_env!`, read when `cargo tauri build` runs)
point that clone at another repository. Leave them unset and the build
behaves as upstream: it clones `open-jarvis/OpenJarvis` on its default branch
with no credential.

| Variable | Meaning |
|---|---|
| `OPENJARVIS_ENGINE_REPO` | HTTPS clone URL of the engine repository |
| `OPENJARVIS_ENGINE_BRANCH` | Branch to clone (`--branch <b> --single-branch`) |
| `OPENJARVIS_ENGINE_TOKEN` | Read token for a private repository |

- The token is passed to `git clone` only through git's environment config
  (`http.<origin>/.extraHeader` as `Authorization: token <t>`, see the
  [Gitea API usage](https://docs.gitea.com/development/api-usage) page, which
  Forgejo shares). It is not on the command line and not stored in the
  clone's `.git/config`. Git prompts and credential helpers are disabled for
  that one command, and error messages have the token masked.
- The token is compiled into the binary, so anyone holding the app can
  extract it. Use a read-only account limited to the one repository.
- The app clones once and never fetches or pulls afterwards, so the engine
  stays at the pinned branch's state at first launch.
- `scripts/windows/build-installer.sh` (the Windows guest build) needs no token:
  it puts a `git archive` of the engine branch (`src`, `pyproject.toml`,
  `uv.lock`, `README.md`, `LICENSE`, `scripts/install`, `deploy/windows`) in the
  installer as `engine/` beside the exe, with a `.engine-bundle` stamp holding
  the commit. First start copies it to `OpenJarvis` in the home folder instead
  of cloning, so git is not required. Rust is not required either: with the
  prebuilt wheel in `wheels/`, the app skips its `cargo` check and passes
  `--no-sources --find-links <wheels>` to `uv sync` and to every `uv run`,
  since `uv run` re-locks and would otherwise look for the crate's source,
  which the bundle does not carry. A later installer with another stamp
  replaces the files of a folder the bundle made, keeping `.venv`; a folder
  without the stamp is never touched. Without `engine/` the clone path above
  applies unchanged.
- A build with `OPENJARVIS_ENGINE_REPO` set does not register the updater
  plugin, so it never auto-updates to upstream's app (the frontend's update
  check fails and is ignored). Ship updates for such a build yourself.

## Building a guest app

Two more compile-time settings make a build start on someone's shared model
instead of the source chooser. Leave them unset and the build is upstream's.

| Variable | Meaning |
|---|---|
| `OPENJARVIS_GUEST_DOOR` | Base URL of an OpenAI-compatible server, e.g. `https://box.example.ts.net:18710` |
| `OPENJARVIS_GUEST_MODEL` | Name of the model served there |

With both set, a first start with no saved source uses the generic
OpenAI-compatible engine at that URL with that model (nothing is downloaded),
and writes a short tool list and a SearXNG `web_search` pointed at
`<door>/v1` into `~/.openjarvis/config.toml`. The same file gets the host's
read-only pages as an MCP server (`owner-pages`, at `<door>/mcp`), whose two
tools reach the engine under their own names, `pages_search` and `pages_read`
(MCP tools are not prefixed), and are on the short tool list; and a small
speech model for meeting recordings (`[speech] model = "small"`,
`compute_type = "int8"`, which a laptop CPU runs). Those keys are written only
when missing, so edits survive restarts and a user's own MCP servers are kept. The "Share your savings" pop-up and
the speech and gateway notices are hidden. The sidebar also hides Agents, Cockpit and Get Started (their URLs still work); Settings → Appearance → "Show advanced pages", shown only in a guest build, brings them back.

Installing a new build over an old one shows the new interface at once: the desktop build ships no service worker (`vite.config.ts` disables `VitePWA` when Tauri sets `TAURI_ENV_PLATFORM`), and on Windows the app deletes, before its window opens, the `EBWebView\Default\Service Worker` folder that builds up to 1.0.1 left behind, which kept serving their cached interface. Chats and settings live elsewhere and are kept. `build-installer.sh` fails a build whose frontend still ships a worker.

On Windows the engine (`uv`, then `jarvis serve` under it) runs in a job object that closes with the app, so quitting, a crash or an installer closing the app ends the whole engine too, and the next start never attaches to an old one. Builds up to 1.0.1 lacked it: their engine can still be running when a newer build is installed over them, so restart the computer once after that install.

The speech model downloads when the engine starts. If that fails (no network yet, a broken download), the engine tries again, at most once a minute, whenever the app asks whether speech is ready, and says "The speech model is loading" meanwhile; before, speech stayed off until the engine restarted.

A newer guest installer for the same door also moves an existing install onto its model: at launch, a saved source that is still the build's door with another model is switched to the build's model (a source the user moved elsewhere is left alone), and the engine lists the model it serves first, so the chat opens on it. `OPENJARVIS_APP_VERSION` sets the installer's version; set it above the version installed on the laptops so the installer replaces it as an update.

When the door queues a chat because the shared model is busy, the chat shows "Waiting for the shared model — N ahead" ("— next" at the front) until the first words arrive; past the door's wait limit the chat ends with an error message instead of an empty answer. This covers a plain chat; a chat run by an agent with tools does not show the place.

A guest build's speech goes through the door's audio routes: a fresh install, and an existing install still on the door at launch, gets `[speech] backend = "openai"`, `tts_backend = "openai_tts"` and `api_base = "<door>/v1"` (the door picks its own voice and model; the backends are written only when missing, `api_base` follows the build's door), so text-to-speech, auto-speak and the microphone work and no speech model is downloaded on the laptop.

A guest build updates itself only from the owner's door, and only when built with the owner's updater key: `OPENJARVIS_UPDATE_KEY=<path>` (a key made with `npx tauri signer generate --ci -w <path>`, its password, if any, in `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`, its public key at `<path>.pub`). `build-installer.sh` then turns the updater on with one endpoint, `<door>/updates/latest.json?current={{current_version}}`, and the owner's public key in place of upstream's, signs the installer and puts it with `latest.json` in `dist/guest-updates` (`scripts/guest-updates.py`; the Linux script adds its AppImage to the same `latest.json` as `linux-x86_64` and its `.deb` as `linux-x86_64-deb`, the key Tauri's updater asks for first when the app was installed from the `.deb`; a `.deb` update installs through a password prompt (pkexec), since `dpkg -i` needs root. Before 1.0.19 the `.deb` was left out, so a `.deb` install offered the AppImage and could not install it). Publishing a version is copying `dist/guest-updates` into the door's updates folder (`~/.local/share/pronis/context/guest-updates` on the owner's box, `PRONIS_GUEST_UPDATES` on `context`); the app checks at start and every 30 minutes, shows "Update available" with a Download button (a guest gets no switch to turn updates off), and on Windows installs it passively and restarts. The door logs each check with the version the app reports, so the owner sees which version each guest runs. Without the key a guest build has no updater at all, as before 1.0.5. Losing the key means the installed apps can only be updated by hand again. Installed public apps poll `releases/latest/download/latest.json` on GitHub, which answers from the newest published non-prerelease release: any other release on `pronis/pronis` must be marked a prerelease; the release workflow lives there (`.github/workflows/app-release.yml`) and builds this repository at the commit it pins, or those apps stop finding updates.

### Linux guest build

`scripts/linux/build-installer.sh` builds the same guest app for Linux x86_64 as an AppImage and a `.deb` (`frontend/src-tauri/target/release/bundle/{appimage,deb}/`). It takes the same variables as the Windows script (`OPENJARVIS_ENGINE_REPO`, `OPENJARVIS_GUEST_DOOR`, `OPENJARVIS_GUEST_MODEL`, `OPENJARVIS_APP_VERSION`, optional `OPENJARVIS_ENGINE_BRANCH`, `OPENJARVIS_UV_VERSION`) and bundles the same three things: the engine (`engine/` plus its `.engine-bundle` stamp), an abi3 `openjarvis_rust` wheel built natively by `scripts/linux/build-wheel.sh` (maturin, or `uvx maturin`), and the pinned uv as `bin/uv`. On Linux Tauri installs these resources in `<prefix>/lib/Pronis/` (not beside the executable), which the app finds through `bundle_dir()`. The wheel is not manylinux-audited, so it needs a glibc as new as the build box's: build on the oldest distro you ship to. The script does not call sudo: if a system package is missing it prints the pacman and apt lines and stops. `npm ci` runs only when `frontend/node_modules` is absent and needs the Node and npm versions `frontend/package.json` asks for.
