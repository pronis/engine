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
