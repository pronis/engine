# Events and news on the owner's phone

The prospects addon suggests events to go to and grades news against the owner's notes. Until now both lived only in the cockpit: the suggestions on the Morning page's Agenda, the news in the drawer beside the clock. The owner asked to see both from the phone app and to approve suggestions there. This page adds an owner-only **Events and news** page to the app, shown under Talk in the menu, and it reaches the box the way Talk does.

## Route and trust

The page sends its frames over the owner's existing Talk socket (`talkLive.ts`): the app opens `wss://<door>/talk`, the door (pronis `context`, `guests.py`) accepts it only for the box owner's Tailscale login and an app origin, and relays to surface's socket as the `phone` principal. The page asks with three kinds: `prospects.suggestions` (answered as `prospects.read`, the same frame an answer gets), `prospects.answer` (`{id, status}` with `accepted`, `refused` or `pending`, exactly what the cockpit's buttons send) and `prospects.news`. The prospects addon marks these three kinds `TALK` (the cockpit or the phone, never an agent token), and the door lists them in `TALK_KINDS`, so it still drops every other prospects kind: the phone cannot change sources, read the log or start a fetch. No new token, no new route, and the cockpit token never leaves the box.

Replies to the page are claimed before Talk reads them (`takeFrames` in `talkLive.ts`), so a refusal of a prospects kind never shows as an error on the Talk page.

## Usage list

1. The owner on the phone, box reachable, addon on: opens Events and news from the menu, reads the suggestions (title, date and time, place, cost, book-by date, a calendar clash, score, why), presses Accept or Refuse; the card leaves the list and an accepted one shows under "Coming up", with a button to take it back. The news below lists the day's graded items (title, source, date, score, why), each opening its link in the browser.
2. A guest, or a box that does not call this person its owner: no menu entry and no route, as for Talk.
3. Addon off, or a box whose addon predates this page: surface refuses the kinds; the page says Events and news is off and how to switch it on (cockpit Marketplace).
4. Box unreachable (phone offline, door down, website sign-in): the page says so at once from the socket's status, keeps what it last read on screen, and holds the buttons; it reads again by itself when the socket comes back, and Try again or Refresh asks at once.
5. An older door that drops the new kinds: no answer within 15 seconds; the page says the box did not answer and that the door updates on its next daily sync.
6. Accept pressed twice, or Refuse pressed while Accept is out: one answer at a time (replies carry no id), every answer button held while one is saving.
7. An answer the box refuses (the suggestion was answered in the cockpit meanwhile, so the id is gone): the error shows on that card and the list stays.
8. The owner view turns off while the page is open: the app leaves it for `/`, as it leaves Talk.

## How it breaks

- New app, old door: frames dropped; covered by the "did not answer" path (vitest, fake timers).
- New door, old addon or none: kinds refused; covered by the off path (vitest).
- New addon, old app: nothing sends the kinds; the cockpit is unchanged (prospects tests: the cockpit's answer still works).
- An agent token (`surface`, `evals`) sending the kinds: refused by the `TALK` rule (prospects `surface_tests`).
- A list read while an answer is out would be taken for the answer's reply: the page does not ask for the list while an answer is out, counts the list reads still out (one may outlive its 15-second wait), and skips a read's reply that lands while an answer is out, since the box replies in order. A second Refresh with a read out asks nothing more.
- The Talk session ends or moves to another door: `takeFrames`' end hook clears the lists, so one box's suggestions never show for another.
- The socket drops mid-answer: the answer gives up after 15 seconds and says it may not be saved; Refresh shows what the box holds.
- Large news files: the phone's reply holds the drawer's day only (at most 200 items, the cockpit's own cap), without the feed list; the frame from surface is not size-limited by the door.
- Skipped, named: no real Android device run (the link opener path through `@tauri-apps/plugin-opener` was not pressed on a device), no live box.

## Checks

- `src/lib/prospects.test.ts`: the real `talkLive` and `connectTalk` against a fake WebSocket whose box answers as surface's handlers do (payloads copied from the addon's handler tests).
- `src/pages/ProspectsPage.test.tsx`: each state the page draws.
- `scripts/phone-check/events.mjs` with `faketalk.py`: the owner build at phone width, menu entry, cards, Accept pressed twice (one frame), keyboard order, overflow.
