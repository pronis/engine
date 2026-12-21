# Owner features on the public app

The Talk page, owner approvals over the Talk socket and the Talk sidebar entry exist only in a build made with `VITE_OWNER_TALK=1`. Every person who runs their own Pronis box should get them from the one public download: the app shows them when the box it is connected to says the signed-in person is that box's owner. The door (pronis `context`, `guests.py`) decides; the app's flag only decides what to show.

## Usage list

1. The owner on their phone over Tailscale, public app: the door answers `owner: true`, Talk starts, the sidebar shows Talk, approvals come over the Talk socket.
2. A guest with the same app on the same door: the door answers `owner: false`; nothing of Talk loads or starts, no error is shown.
3. The owner's desktop app on the box's door (a saved guest door profile): asked through the door of `guest_door`, same answer as the phone.
4. A desktop app on a model on this computer or an own API key: no door, no question asked, owner features stay off.
5. An older door without the endpoint (404), a door that is down, slow or answers garbage: not owner, shown nowhere.
6. The owner's existing owner APK (`VITE_OWNER_TALK=1`, updates from `android-owner.json`): behaves as today, no question asked.
7. The door answer flips (a different Tailscale login on a reconnect): the UI follows the latest answer; the door refuses the socket regardless. The door is asked again when the app comes back to the foreground, when the network returns, or on a retry after no answer, not on a timer: a door that stops saying yes takes Talk away only at the next of those.
8. The app opens on Talk by itself only when the first door question of the run says yes; a yes that arrives after a wait or a no leaves the person on the page they began on.

## How it breaks

- Older door lacks `/owner`: 404 reads as not owner (vitest).
- Door older app: the new route is one more route; no existing route changes (context tests).
- Stranger without a login header, a guest login, a web-door login: every owner-only route refuses (context tests: `/talk`, `/owner`, the `-owner` update files, `/agent` writes).
- Non-JSON, `owner: "true"` (a string), any 4xx: not owner. A timeout, a network error or a 5xx is no answer: a phone the same door already called its owner stays owner (it resumed before its network came back), every other phone stays not owner (vitest).
- No answer at cold start (Tailscale still connecting; `online` never fires for a VPN): the app asks again after 5 s, doubling to 60 s, until the door answers; the retry stops when the app unmounts (vitest, fake timers).
- A yes from door A followed by no answer from door B is not owner: the kept yes is for the same door only (vitest).
- The owner view turns off while Talk is open: `stopTalk` closes the socket, forgets the told ids and the asked flag, and on Android stops the background listener, clears its saved address and its approval and question notifications (`HaiKeepAlive.stop`, an `ACTION_STOP` intent, so a start sent a moment earlier still reaches `startForeground`); sticky restarts would otherwise reconnect to the old door until uninstall, and a card's button would restart the service. A service started with no address ends at once and is not sticky. The door changes while the person stays owner: `startTalk(newBase)` closes the old socket, clears the session and hands the new address to the listener (`keepAlive.start`); `stopTalk` does not run. Not compiled or run on a device here.
- On the Talk page when the owner view turns off: the app goes to `/`, never a blank page.
- A desktop owner keeps the computer's own engine approvals (`fetchPendingApprovals`); only the phone build reads approvals over the Talk socket (`approvalsOverTalk`), and only the phone build notifies Talk's approvals and questions (the bell cannot show them on desktop).
- Talk must not start before a positive answer: no `startTalk()`, no socket (vitest).
- Build flag forces owner on and asks nothing (vitest).
- Public builds keep updating from GitHub; the owner update channel is untouched (existing `androidUpdate` tests).
- Skipped, named: no real Android device run, no real Tailscale.

## Chunks

1. Door `GET /owner` (context): answers `{"owner": bool}` for the caller's Tailscale login, app origin only. Done when the tests of every owner-only route refusing a stranger and a guest pass, and the full context suite and `.conductor-check` are green.
2. App runtime gate (`frontend/src/lib/ownerGate.ts`): asks the door after connecting and on return to the app; only an answer from the door changes the result, and a phone never told yes stays not owner. Done when its vitest cases (yes, no, error, old door, build flag) pass.
3. Wire the five build-flag sites onto the gate (`App.tsx`, `Sidebar.tsx`, `ApprovalsTab.tsx`, `sources.ts`, `talkLive.ts`); Talk code stays lazily loaded. Done when vitest, `tsc --noEmit` and the production build pass.
4. Docs: `scripts/phone-check/README.md`; pronis docs named in the report.
