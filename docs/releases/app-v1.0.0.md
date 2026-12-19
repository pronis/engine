Pronis is a personal AI assistant you run yourself, built to make you more capable rather than to do your thinking for you, and shared between friends on trust instead of rented from a big company. This first public release is its app: the chat, for Windows, Linux and Android.

The quickest start: install [Ollama](https://ollama.com), open the app, and choose a model on this computer. Your chats stay on your machine.

On first launch the desktop app asks where its answers come from:

- **A model on this computer.** With Ollama installed, the app downloads a model sized to your computer's memory and runs it there.
- **A friend's Pronis.** Paste the address a friend gives you, and chat with the model their computer lends you over [Tailscale](https://tailscale.com) ([Borrowed AI, explained](https://htmlpreview.github.io/?https://github.com/pronis/pronis/blob/main/docs/borrowed-ai.html)).
- **Your own API key**, for any OpenAI-compatible service.

The Android app has no model of its own. It connects to a Pronis box, yours or a friend's.

A box is a Linux computer running the whole of Pronis. There it also reads your mail, keeps your agenda, writes you a morning page, researches questions in the background and runs coding agents, with a local model by default and a cloud model only when you allow one. The [Pronis README](https://github.com/pronis/pronis#readme) shows all of it and how to [set up your own box](https://github.com/pronis/pronis#your-own-box-linux).

## Download

- **Windows:** `Pronis_latest_x64-setup.exe`
- **Linux:** `Pronis_latest_amd64.AppImage`, or `Pronis_latest_amd64.deb` on Debian and Ubuntu
- **Android:** `Pronis_latest.apk`

The other files are the same apps with the version in their name, the update manifests the apps read (`latest.json`, `android.json`), and `SHA256SUMS` to check a download. Installed apps find updates in the latest release here and check each one against the release's signing key before installing it.

## Before you install

- **Windows** shows a SmartScreen warning because the installer is not code-signed yet. Choose "More info", then "Run anyway".
- **Android** asks you to allow installs from your browser or file manager, once.
- If a friend sent you an earlier Pronis or OpenJarvis build, this release is signed with a new key. On Android, uninstall the old app first. On the desktop, install this one, close the old app and uninstall it, leaving its "delete the application data" box unticked: your settings and chats carry over.

Pronis is built on [OpenJarvis](https://github.com/open-jarvis/OpenJarvis), an open-source, local-first agent framework, forked in [pronis/engine](https://github.com/pronis/engine). It is an unofficial fork, not endorsed by the OpenJarvis authors.
