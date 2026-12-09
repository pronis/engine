# Phone build checks in a headless page

Drives the phone build (`VITE_REMOTE_AGENT=1`) at 412x915 through Chrome's DevTools protocol, with no Playwright install. Run from `frontend/`, unsandboxed:

```sh
VITE_REMOTE_AGENT=1 VITE_API_URL=http://127.0.0.1:18799/agent npx vite --port 5191 --strictPort --host 127.0.0.1 &
C=~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell
node scripts/phone-check/toast.mjs $C http://127.0.0.1:5191/ /tmp/toast.png        # toast under the top bar
node scripts/phone-check/queue.mjs $C http://127.0.0.1:5191/ /tmp/out queue          # door down: queue two, reload
python3 scripts/phone-check/fakedoor.py 18799 /tmp/out/chat.log &                     # the door comes back
node scripts/phone-check/queue.mjs $C http://127.0.0.1:5191/ /tmp/out flush          # one joined request, answered
node scripts/phone-check/page.mjs $C http://127.0.0.1:5191/settings /tmp/settings.png  # whole page, sliders, overflow
node scripts/phone-check/picture.mjs $C http://127.0.0.1:5191/ photo.jpg /tmp/out [1280]  # attach, send, bubble
node scripts/phone-check/image.mjs $C http://127.0.0.1:5191/ /tmp/out [1280]            # Image chip, a made picture
node scripts/phone-check/document.mjs $C http://127.0.0.1:5191/ /tmp/out [1280]         # a made document, its three saves
```

`page.mjs` answers the first-run sharing question "no", screenshots the whole scrolling page and prints each slider's size and every element wider than the screen; a fourth argument sets the width (1024 for the desktop layout).

`queue` prints the offline note, the number of "Waiting to send" marks and the send button's state; `flush` waits up to 45 s (the `api` source polls every 30 s) and `chat.log` holds each chat request the fake door got. Kill vite and the fake door by PID afterwards.

`picture` attaches a picture through the file input, sends it with a question and prints the chip's name and each sent picture's natural size (a large photo comes out at 1280 px on its longest side); then loads the page again and prints the pictures still shown (they come back from IndexedDB); `composer-<width>.png`, `sent-<width>.png` and `reloaded-<width>.png` show the chip, the bubble and the bubble after the reload, and the fake door's log holds the `images` the chat carried.

`image` presses the Image chip, asks for a picture and prints its `aria-pressed` and the shown picture's natural size and width; the fake door answers a chat carrying `use_tool` with the tool's events and a 64x64 PNG, its log holds the `use_tool` the chat carried, and `image-<width>.png` shows the answer; it presses Save picture with a stand-in for the Android gallery bridge and prints what the bridge got and the button's label; it then blocks `/v1/images/`, loads the page again and prints the picture still shown from the device's copy (`image-offline-<width>.png`).

`document` asks for a document; the fake door answers a chat mentioning "document" with `document_write`'s events and serves a stand-in of each format with its real type. It prints the card's title, the preview's heading and table cells, the three buttons and any element wider than the screen (`document-<width>.png`); then presses each Save with a stand-in for the Android Downloads bridge (`HaiFiles`) and prints what the bridge got (data-URL prefix, file name, type) and the buttons' labels (`document-saved-<width>.png`).

`talk` drives the owner build's Talk page (`VITE_REMOTE_AGENT=1 VITE_OWNER_TALK=1`, `VITE_API_URL` pointing at the fake socket) against `faketalk.py <port> <log>`, which stands in for the door's `/talk` socket and its health route and speaks hai-surface's frames: a snapshot with two messages and a pending approval, a talk list, a streamed reply with a tool call to each `chat` frame, and the approval resolved once the page answers it (run it with `EvolveJarvis/.venv/bin/python`, which has `websockets`). `node scripts/phone-check/talk.mjs $C http://127.0.0.1:5191/talk /tmp/out <log> [width]` prints the connection state, the approval card's text, the `approval` frame Approve sent and the cards left after it resolved, the message count before and after a sent chat, the streamed reply's text, the `chat` frame the socket got, the drawer's talks and every element wider than the screen; `talk-<width>.png` and `talk-drawer-<width>.png` show the thread and the drawer. Start vite with `--no-open` and kill vite and the fake socket by PID.

`talk-edit` asks a question against `faketalk.py <port> <log>`, waits for the answer and prints how many edit buttons the thread shows (only the last question has one) and which message carries it; it edits that question, sends it and prints the edit buttons during the answer (none), the `chat.regenerate` frames the fake got and the edited question they carried, the questions and answers left on screen (the old question and its answer are gone) and the edit button after. `node scripts/phone-check/talk-edit.mjs $C http://127.0.0.1:5191/talk /tmp/out <log> [width]`; `talk-edit-<width>.png` shows the result.

`talk-turn` drives the owner build's Talk page through an answer, against `faketalk.py <port> <log> 1.5` (the third argument is the seconds before the reply's tool call, so the answer runs long enough to act during it). `node scripts/phone-check/talk-turn.mjs $C http://127.0.0.1:5191/talk /tmp/out <log> [width]` prints the bubble holding each part of a reply that wrote text, called a tool and went on (the first text and the tool must be in different bubbles); then, during a second answer, the drawer's talks, whether an old talk opened from it stays on screen every 250 ms while the fake resends the live thread as a resync would, and whether it is still shown once the answer ends; the delete crosses enabled and disabled, the `talk.delete` frames after one tap and after two, and the talks left; and last, the approvals bell's count, the dock's rows from the Talk socket, the `approval` frame its Approve sent and the rows and count left. `talk-cut-<width>.png`, `talk-reading-<width>.png`, `talk-drawer-rows-<width>.png` and `talk-dock-approvals-<width>.png` show each step.

## The installed apps

These drive the real apps, not a page in Chrome: Chrome and the Android WebView hand a stream over in whole frames, while the desktop app's WebKitGTK cuts them mid-line, so a stream bug can show only in the desktop app (1.0.18 showed no document card there).

`android-document.mjs` runs the `document` check in the APK installed on an emulator, with the real `HaiFiles` bridge. The door URL is baked into the APK, so the script intercepts every request to it through DevTools (`Fetch`) and answers from the fake door; no real door or login is touched. Unsandboxed:

```sh
adb install -r OpenJarvis.apk && adb shell am start -n com.openjarvis.staff/.MainActivity   # never monkey: it turns the phone's auto-rotate on
adb forward tcp:9338 localabstract:$(adb shell cat /proc/net/unix | grep -o 'webview_devtools_remote_[0-9]*' | head -1)
python3 scripts/phone-check/fakedoor.py 18799 /tmp/out/chat.log &
node scripts/phone-check/android-document.mjs 9338 <door origin baked into the APK> http://127.0.0.1:18799 /tmp/out
adb shell ls "'/sdcard/Download/HAI OS'"   # the three files
```

It prints whether the bridge exists, the three buttons, their labels after each Save and every door request it answered; `android-document.png` and `android-document-saved.png` show the card before and after.

`android-talk.mjs` runs the `talk` check in the owner APK (`VITE_OWNER_TALK=1`): it injects a WebSocket wrapper before the page loads that points the baked-in `wss://<door>/talk` at `faketalk.py`, lifts the APK's CSP for the check (it allows `wss:` only, the fake is plain `ws:`), answers door HTTP requests from the fake, opens Talk from the menu and prints the menu entry, the socket URL the page asked for, the status, the approval card and the `approval` frame its Approve sent, the message counts before and after a sent chat, the chat frames the fake got and the drawer's talks (`android-talk*.png`); it also hands the shell's background listener (`HaiKeepAlive.start`, `KeepAliveService.kt`) the fake's address, so a second socket opens; then it presses Home, waits for the page to go hidden, has the fake push a new approval (`GET /push-approval`) and prints whether Android posted the "Approval waiting" notification (`dumpsys notification`). With `BG_WAIT_S=420` it stays in the background past Chromium's ~5 minute freeze of a hidden page and pushes again; for Doze, run `adb shell dumpsys deviceidle force-idle` and `curl localhost:<fake port>/push-approval`. Grant the permission first: `adb shell pm grant com.openjarvis.staff android.permission.POST_NOTIFICATIONS`. Run `adb reverse tcp:18798 tcp:18798` and `faketalk.py 18798 <log>` first, then `node scripts/phone-check/android-talk.mjs 9338 <door origin> 18798 /tmp/out <log>`.

`talk-background` reproduces a Talk answer that ends while the page is frozen in the background. Against a built owner bundle served by `vite preview` (the service worker must control the page, or its first activation reloads it) and `faketalk.py <port> <log> 20`: `CUT=drop|stall FROZEN_S=150 node scripts/phone-check/talk-background.mjs $C http://127.0.0.1:5291/talk <fake port> /tmp/out [width]`. It sends a question, marks the page hidden, freezes it with `Debugger.pause`, then has the fake cut the socket (`GET /drop` closes every socket) or leave it open and silent both ways (`GET /stall`, a link the phone's network dropped without a close); it resumes, shows the page and prints whether the answer is drawn, whether the page reloaded, the status and error line, and their timeline (`talk-background-<width>.png`).

`android-background.mjs` is the same journey in the owner APK on an emulator: Home, `GET /drop` (or `CUT=stall`), `BG_WAIT_S` seconds away (past ~300 Chromium freezes the hidden page), then back to the app. Run `adb reverse tcp:<port> tcp:<port>` and `faketalk.py <port> <log> 3` first: `node scripts/phone-check/android-background.mjs <devtools port> <door origin> <fake port> /tmp/out com.openjarvis.staff`.

`fakemodel.py <port>` stands in for the model behind the desktop app's own engine: an OpenAI-compatible endpoint that answers a request offering `document_write` with one call to it ("Lettre à Marie", with a table), then a short reply. Point the app's `~/.openjarvis/inference.json` host at it and the real engine runs the real tool, card and save dialog. Run the AppImage on a private X server (`Xvfb :97`, with `DISPLAY` and `WAYLAND_DISPLAY` unset) inside `pasta --config-net -t none -u none -T none -U none -- unshare -m --map-current-user`, so its engine's port 8000 never reaches the host: pasta's default `-t auto` forwards it and takes the port from whatever already holds it. Drive it with `xdotool` on `:97` only, and screenshot with `ffmpeg -f x11grab -i :97`.
