# Events and news on the owner's phone

The prospects addon suggests events to go to and grades news against the owner's notes. Until now both lived only in the cockpit: the suggestions on the Morning page's Agenda, the news in the drawer beside the clock. The owner asked to see both from the phone app and to approve suggestions there. This page adds an owner-only **Events and news** page to the app, shown under Talk in the menu, and it reaches the box the way Talk does.

## Route and trust

The page sends its frames over the owner's existing Talk socket (`talkLive.ts`): the app opens `wss://<door>/talk`, the door (pronis `context`, `guests.py`) accepts it only for the box owner's Tailscale login and an app origin, and relays to surface's socket as the `phone` principal. The page asks with four kinds: `prospects.suggestions` (answered as `prospects.read`, the same frame an answer gets), `prospects.answer` (`{id, status}` with `accepted`, `refused` or `pending`, exactly what the cockpit's buttons send, and `feedback: {want, note}` beside the status or instead of it), `prospects.news` (`{range}`: `week`, `month` or `starred`; the latest day when absent) and `prospects.star` (`{url, starred}`, answered with the same two fields or `{url, error}`). The prospects addon marks these four kinds `TALK` (the cockpit or the phone, never an agent token), and the door lists them in `TALK_KINDS`, so it still drops every other prospects kind: the phone cannot change sources, read the log or start a fetch. No new token, no new route, and the cockpit token never leaves the box.

Replies to the page are claimed before Talk reads them (`takeFrames` in `talkLive.ts`), so a refusal of a prospects kind never shows as an error on the Talk page.

## Layout

Two tabs at the top, **Events** and **News**, split the page so each list starts at the top of the screen instead of the news sitting below every card. The tab bar stays put while the list scrolls, Events carries the number of suggestions waiting, and each tab keeps its own scroll position. The tabs follow the ARIA tabs pattern: arrow keys, Home and End move between them, only the selected tab is in the Tab order, and each panel is labelled by its tab. Events opens first, since that is where an answer is waiting.

## Feedback, stars and older news

A speech-bubble button on a card, and on a row under Coming up, opens **More like this** and **Less like this** and a "Why?" field. It is saved by its own button, or goes along with Accept or Refuse when one of those is pressed first, so typed text is never lost to the button beside it. Feedback rides on `prospects.answer` rather than a kind of its own because it changes the same record and gets the same reply.

The News tab has four buttons: **Latest** (the day the drawer shows), **Week**, **Month** and **Starred**. Each list is ordered by score. A list read in this session shows at once when it is chosen again, while the box is asked; only the latest day is kept for offline. The star is drawn filled as soon as it is pressed and goes back, with the reason on its row, when the box refuses it or does not answer. An item whose star was just taken back stays in Starred until the list is read again, so a wrong press can be undone.

## Offline copy

The phone keeps the last suggestions and news it read in `localStorage`, under a key hashed from the door's address and the token (`talkCopy.ts`'s `copyKey`, prefix `oj-prospects-copy-v1:`), as Talk keeps its thread. Opening the page shows that copy at once, with "Kept at 08:42, asking the box for the latest…" until the box answers, and while the box is unreachable it stays on screen with "Showing what this phone kept at 08:42" and the buttons held. Each list the box sends replaces its half of the copy. A reply that carries only an error keeps the lists on screen and the copy; one that says the addon is off empties the page but leaves the copy for when it is switched back on. Until the box has sent its own list, the buttons stay held on the copy's cards, since they may be days old: while the socket is down, while a door never replies, and after a reply carrying only an error. A handler failing on the box once (surface's `error` frame) shows its message and keeps the lists; only `refused` means the addon is off. Another door's or token's copy, or one an older version wrote under its own prefix, is deleted the first time the page loads, and a copy missing a field the page reads is deleted, never shown. When the Talk session ends (the phone stops being the owner's, or moves to another door), `talkLive`'s `clearSession` deletes every `oj-prospects-copy-` key, whether or not the page was opened in that session; a plain reconnect keeps the copy. Saving is best effort: a full storage leaves the page working without a copy.

## Usage list

1. The owner on the phone, box reachable, addon on: opens Events and news from the menu, reads the suggestions (title, date and time, place, cost, book-by date, a calendar clash, score, why), presses Accept or Refuse; the card leaves the list and an accepted one shows under "Coming up", with a button to take it back. The news below lists the day's graded items (title, source, date, score, why), each opening its link in the browser.
2. A guest, or a box that does not call this person its owner: no menu entry and no route, as for Talk.
3. Addon off, or a box whose addon predates this page: surface refuses the kinds; the page says Events and news is off and how to switch it on (cockpit Marketplace).
4. Box unreachable (phone offline, door down, website sign-in), including on a fresh start of the app: the page says so at once from the socket's status, shows what it last read (from this session, or the phone's copy), with when it was kept, and holds the buttons; it reads again by itself when the socket comes back, and Try again or Refresh asks at once.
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
- An addon older than feedback: feedback alone is refused and the card says the box cannot take it yet; with Accept the answer is saved and the accepted row says the same. With Refuse the card is gone, so nothing says the reason was dropped.
- An addon older than ranges answers every range with its latest day and no `range`: the page says so and never shows that day as the week. One older than stars sends no `starred`, and no star is drawn.
- A door older than stars drops the frame: the star goes back after 15 seconds.
- A range left while its list was on the way: the late reply is kept for later and does not replace the list on screen.
- The Talk session ends or moves to another door: `takeFrames`' end hook clears the lists, so one box's suggestions never show for another; the next load reads only the new door's copy and deletes the others.
- A copy from before a shape change: the key's version prefix changes, so it is never read, and the load deletes every `oj-prospects-copy-` key but the current one.
- A copy days old while the door never answers (an older door, a hung box): the buttons are held on `unreachable` as well as on a dropped socket.
- The socket drops mid-answer: the answer gives up after 15 seconds and says it may not be saved; Refresh shows what the box holds.
- Large news files: the phone's reply holds the drawer's day only (at most 200 items, the cockpit's own cap), without the feed list; the frame from surface is not size-limited by the door.
- Skipped, named: no real Android device run (the link opener path through `@tauri-apps/plugin-opener` was not pressed on a device), no live box.

## Checks

- `src/lib/prospects.test.ts`: the real `talkLive` and `connectTalk` against a fake WebSocket whose box answers as surface's handlers do (payloads copied from the addon's handler tests).
- `src/pages/ProspectsPage.test.tsx`: each state the page draws, the tab wiring (roles, ids, Tab order, hidden panel) and the key handling.
- The tabs were also pressed once in headless Chrome (clicks, arrows, Alt-arrow ignored, Home, focus following, scroll kept per tab); that harness was not committed.
- `scripts/phone-check/events.mjs` with `faketalk.py`: the owner build at phone width, menu entry, cards, Accept pressed twice (one frame), feedback alone and with Refuse, a star, each range, keyboard order, overflow and buttons under 44 px.
