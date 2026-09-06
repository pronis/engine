# Frontend redesign — audit of the built product against REDESIGN.md

Read `REDESIGN.md` first; this grades the code that landed for it against that
spec, task by task. Nothing here changes code or gates anything — it is a
report on what holds, what half-holds and what is missing.

Scope: the eleven commits `5cb1f6d6` (B1) through `80428b94` (P4) on this
branch. Every file reference below is to the tree at `80428b94`; line numbers
rot, so each one names the symbol it points at.

## Current-state evidence

Both gates were run once for this audit, with `DISPLAY` and `WAYLAND_DISPLAY`
unset and no backend running. Closing lines, verbatim:

`node_modules/.bin/vitest run` in `frontend/`:

```
 Test Files  26 passed (26)
      Tests  154 passed (154)
```

`./frontend/check.sh` — two runs, one per layout mode, abbreviated to the two
`OK:` lines it ends with (the middle of each line is quoted in full in the task
log; the head and tail are what matters here):

```
OK: check.sh [move] — ui.json moved -> tabs Sessions/Overview/Activity/Approvals/Senses, dock system:System,now:Now,approvals:Approvals; ?ui=off -> baseline; shell rendered, ribbon "IdleOpenJarvis backendunreachable0sfixAgent event stream…", dock {"system":"offline","now":"offline","approvals":"offline"}, notifications 5 unread incl. "OpenJarvis backend is offline", avatar offline/offline click -> /cockpit, /dashboard -> /cockpit?tab=overview, tabs … + authored system:System/broken:Broken (System 3 stats/4 dashes; broken -> card in its tab only, Overview and System clicks land), settings: bad paste "/slots/0/tab", paste -> dock approvals:Queue,now:Now, reset -> system:System,now:Now,approvals:Approvals, catalog paste/reset round trip, no reload; active frame offline, activity offline, ui frame -> heading "Stubbed panel" badges one/two unknown placeholder, no script/handler, composer up with no transcript strip, screenshot 515814 bytes at /tmp/claude-1000/oj-check-cockpit-move.png

OK: check.sh [corrupt] — ui.json corrupt -> baseline DOM unchanged, chip "Expected ',' or '}' after property value in JSON at position 43 (line 1 column 44)"; shell rendered, ribbon "…", dock {"now":"offline","approvals":"offline","system":"offline"}, notifications 5 unread, avatar offline/offline click -> /cockpit, /dashboard -> /cockpit?tab=overview, tabs Overview/Activity/Approvals/Senses/Replay + authored system:System/broken:Broken, settings: bad paste "/slots/0/tab", reset -> now:Now,approvals:Approvals,system:System (= baseline), catalog paste/reset round trip, no reload; active frame offline, activity offline, screenshot 426354 bytes at /tmp/claude-1000/oj-check-cockpit-corrupt.png
```

Both gates are green as they stand.

## The task table

"Observable" below means the observables the §5/§6 entry itself lists — those
are what the task promised. Where the entry's **Build** list contains something
the observables do not cover and the code did not deliver, it is called out in
the note rather than hidden behind the green.

| task | verdict | proving reference | note |
|---|---|---|---|
| **B1** shell, source registry, cockpit | **met** | `lib/sources.test.ts` "shares a single interval between two subscribers and stops with the last"; `components/SurfaceFrame.test.tsx` covers all four states incl. "offline: title, the detail verbatim, downtime, the fix link, no children"; `check.sh` asserts a non-empty `[data-ribbon]`, an offline `api` chip, 5 built-in cockpit tab headers and a 515 KB screenshot | The registry is real: `createSourceRegistry` in `lib/sources.ts` starts one timer per id on the first subscriber and clears it with the last; `SOURCES` ships the six the spec names with `gateway` short-circuited to `absent` by `configured()`. `StatusRibbon` has no `return null` branch. **But the stated consolidation is half done** — see finding 2. |
| **B2** dock Now/Approvals/System | **met** | `components/Dock/Dock.test.tsx` "offline: the chip, the verbatim error, and no numeric zeros anywhere" and "absent is not offline"; `check.sh` opens the dock, asserts 3 tab headers, a `[data-surface]` body per tab that is not `ok`, and `/dashboard` landing on `/cockpit?tab=overview` | `SystemPanel.tsx`, `ApprovalBell.tsx`, `SystemPulse.tsx`, `pages/DashboardPage.tsx` are all gone from the tree; `ChatPage.tsx` is four lines and renders `ChatArea` alone. The bell is now `[data-approvals-count]` on the ribbon, suppressed to a chip when the queue is unreadable (`StatusRibbon`, `pendingCount === null` when the source is not `ok`/`empty`) — `check.sh` asserts the count is absent with the backend down. |
| **B3** avatar, click to cockpit | **met** | `components/Avatar/Avatar.test.tsx` "priority: offline > warning > speaking > listening > thinking > idle" and "offline: ring carries data-avatar-state and the label, small and large"; `check.sh` finds exactly 2 orbs, both `offline`, and a CDP click landing on `/cockpit` | `avatarStateFrom` in `Avatar/useAvatarState.ts` is pure and matches the spec's priority exactly. Speaking/listening arrive as counters through `reportSpeaking`/`reportListening`, wired from `Chat/AudioPlayer.tsx` and `hooks/useSpeech.ts`. The orb needs no network of its own. |
| **B4** activity, live slice and record | **met** | `lib/activity.test.ts` "the same tool-call id twice is one row, amended from arguments to result" and the 300-cap test; `components/Cockpit/ActivityTab.test.tsx` "offline: the rows already collected stay under the chip that says the stream dropped and since when"; `check.sh` asserts the `agents-ws` frame, its copy/clear controls, ≥2 filters and the "Nothing yet." sentence with no backend | `lib/activity.ts` normalizes all three shapes; `openRow` is what makes a row grow in place. `store.ts` routes the old `addLogEntry` straight into `pushActivity`, so `logEntries` is genuinely replaced rather than shadowed. `pages/LogsPage.tsx` is deleted. |
| **B5** generative UI in the chat | **met** | `lib/a2ui/render.test.tsx` "a payload carrying `<script>` and an onclick prop yields neither in the markup", the placeholder test, the throwing-node test, and "covers every component name in the shipped a2ui-catalog.json (drift guard)"; `check.sh` drives a stubbed SSE turn and asserts the block DOM inside the assistant bubble with `scripts === 0`, `handlers === 0` and a visible unknown-component placeholder | `render.tsx` only ever calls `createElement(rule.tag, …)` with `rule` looked up by `hasOwnProperty` on the catalog; `catalog.ts` rejects any rule whose `tag` is outside a 34-name `SAFE_TAGS` set. No `dangerouslySetInnerHTML`, `eval` or `new Function` anywhere under `lib/a2ui/`. `MessageBubble.tsx` renders the blocks between the tool-call cards and the prose body, as specified. |
| **B6** live voice transcript preview | **met** | `components/Chat/TranscriptPreview.test.tsx` covers idle / recording / transcribing / error plus "offline backend, idle: the source chip with its detail and fix — distinct from absent"; `lib/store.composer-draft.test.ts` "a completed transcription lands in the draft and no message is sent"; `check.sh` asserts the composer textarea is up and **no** `[data-transcript-preview]` mounted with no speech backend | `useSpeech` gained `interim`, `elapsedMs` and the `partialSource` plug point and depends on no streaming route, exactly as the spec required. `InputArea` gates the strip on `speechSource.state !== 'absent'`, so `absent` mounts nothing and the mic tooltip stays the answer. The plug point has no producer yet — that is the spec's stated upgrade path, not a gap. |
| **B7** notifications | **met** | `lib/notifications.test.ts` "a source flapping offline → ok → offline is two entries, not one" and "the same id twice is one entry"; `components/Dock/Dock.test.tsx` "ribbon: the unread badge count matches the store and is absent at zero"; `check.sh` finds an `api`-offline notification in the dock Now feed with no backend and asserts `badge === feed unread count` | One normalizer, `toNotification`, over five input shapes. Toast is the existing `sonner` with `visibleToasts={1}` plus `toast.dismiss()` before each show. No `new Notification` / `requestPermission` anywhere in `src/`, as the spec required. The gateway `CUSTOM` branch is normalizer-only — see finding 5. |
| **P1** bindings and `each` | **met (observables) — inert in the product** | `lib/a2ui/bind.test.ts` covers absolute, relative-in-`each`, missing key and step-into-non-object; `lib/a2ui/render.test.tsx` "each over a model path yields one child per item with per-item values"; `lib/a2ui/model.test.tsx` "round-trip: the page JSON is byte-identical after seeding, rendering and patching the model" | All three observables hold, and the structure/data separation the spec asked for is real (`copyAlong` copies containers along the patched path only). **But nothing in the app ever calls `modelStore.seed` or `.patch`** — the only reference outside `model.ts` is `AuthoredTab.tsx` reading it. Every `{path}` in a shipped page therefore resolves to a dash, which is what `check.sh` reports as "System 3 stats/4 dashes". See finding 1. |
| **P2** `ui.json` over the registry | **met** | `lib/surfaces.test.ts` covers all four spec cases — absent file identical to `SLOTS`, valid file reordered, truncated file identical plus an offline `ui-config` status, hiding a non-optional slot leaves it in place — plus "kill switch: the file is never fetched and the baseline stays"; `check.sh` ran twice as the spec demands, `[move]` and `[corrupt]`, both quoted above | `mergeLayout` iterates the **base** array and only ever copies `title`/`tab`/`order` off the file, so `zone` and `optional` can never come from data. `loadLayout` treats a non-JSON content-type as a missing file (an SPA host answering `index.html`), which is the right call and not something the spec anticipated. |
| **P3** authored pages as cockpit tabs | **met** | `components/Cockpit/AuthoredTab.test.tsx` "a broken page: every valid sibling renders and each bad node is its own placeholder" and the kill-switch test; `check.sh` asserts `system:System,broken:Broken` after the built-in five, the broken page's card confined to its own tab with 7 headers, no `[data-surface]` frame, ribbon and body alive, and CDP clicks on Overview and System both landing | Tab keys are `page-<id>` (`createPagesStore`), so an authored page can never shadow a built-in tab — a stronger guarantee than the spec asked for. `PageFrame` deliberately re-throws a load error so a bad file and a bad render land on the same card. |
| **P4** Settings → Interface | **met, with one wording deviation** | `pages/SettingsPage.interface.test.tsx` "each malformed input names the first error by its path, not a stack trace" and "writes the layout in effect back as a ui.json that reproduces it"; `check.sh` asserts a bad paste naming `/slots/0/tab`, a good paste reshaping the dock to `approvals:Queue,now:Now`, `window.__ojSameDocument === 1` (no reload), and reset restoring the pre-paste dock | The paste applies **in memory only** — no file is written, which `README-ui.md` states plainly. Consequently "reset to default restores the baseline DOM exactly" is literally true only when the served file is absent or rejected; with a valid `ui.json` served, reset restores *that file's* layout. `check.sh` asserts the literal spec wording in the `[corrupt]` run and the file's layout in the `[move]` run. Defensible reading — the file is the default — but not what §6 says. |

## The §7 invariants

| # | invariant | verdict | enforcing line, or the hole |
|---|---|---|---|
| 1 | **Kill switch** — `?ui=off` renders the baseline DOM identically | **holds for the layout layer, asserted narrowly** | `customLayerEnabled()` in `lib/surfaces.ts` reads `?ui=off` and `oj-ui-custom`; it gates `createLayoutStore` (the fetch is never issued) and `createPagesStore` (`if (!enabled()) return state`). Proven by `surfaces.test.ts` and `AuthoredTab.test.tsx`, and by `check.sh` asserting `?ui=off` yields the five baseline cockpit tabs, `now:Now,approvals:Approvals,system:System` and **no** `ui-config` chip. **Hole:** `check.sh` compares the layout-bearing DOM (tab keys, titles, dock tab string, chip presence), not the full DOM, so a Layer-2 change that leaked into markup elsewhere would pass. **Second hole:** the catalog is Layer 1 by B5's design, so a served `a2ui-catalog.json` survives `?ui=off` — a bad catalog cannot be killed from the URL. |
| 2 | **Additive only** — no custom file removes a non-optional slot, changes a route, or replaces a baseline component | **holds** | `mergeLayout`: `if (e.hidden && slot.optional) continue;` — a `hidden` on a non-optional slot falls through to the push. The merge builds from `base`, so an id the file invents is simply never reached, and `zone`/`optional` are always the hardcoded values. Routes are JSX literals in `App.tsx` with no data path into them. Authored tabs are namespaced `page-<id>`. Tests: `surfaces.test.ts` "hiding a non-optional slot leaves it in place" and "merge never changes zone or optional". |
| 3 | **Late loading** — fetched after first paint; a file that never resolves cannot delay or blank the baseline | **partial — the second half is proven, the first is not** | The never-resolving half holds and is tested: `createLayoutStore` returns `{ slots: base }` until the promise settles, and `surfaces.test.ts` "serves SLOTS before the file resolves, and forever if it never does" pins it. The **after first paint** half is structural only — the fetch is kicked off from `subscribe()`, which `useSyncExternalStore` calls in a passive effect. **No test and no `check.sh` assertion covers it**, so moving the fetch to module scope or into the render phase would break the invariant with every gate still green. |
| 4 | **Isolation** — an authored page that throws is contained; other tabs stay interactive | **holds** | `AuthoredTab` wraps `PageFrame` in `components/ErrorBoundary.tsx` per page, and `PageFrame` throws a load error on purpose so both failure kinds share the one card. `check.sh` serves a deliberately cut-off `broken.json` and asserts `broken.cards.join() === 'broken'`, `broken.frames === 0`, `broken.headers === 7`, the ribbon and body still present, then CDP-clicks Overview and the System page and asserts both render their content. |
| 5 | **No new authority** — no network call, no storage, no component the catalog does not define | **holds in the authority sense; the letter of "no storage" is contradicted by P2 itself** | Components: `render.tsx` resolves a name only via `hasOwnProperty(catalog, name)` and only ever `createElement`s `rule.tag`, which `validateCatalog` restricts to `SAFE_TAGS`; values reach the DOM as text children and `data-*` only. Network: Layer 2 adds two same-origin static GETs, `/ui.json` and `/pages/*.json` — no new host, no new API. Storage: it **does** add one `localStorage` key, `oj-ui-custom`, which P2 explicitly mandates as the persisted kill switch. The invariant as written and the task that implements it disagree; the authority reading (nothing new reachable, nothing new executable) holds. |

## Stepping back

**§2 — the shape.** Realised, and faithfully. The three zones exist with the
rule each was given: the ribbon always renders and is loudest when everything
is down (the `check.sh` ribbon dump with no backend is six chips and a count of
five), the dock is collapsible and carries nothing the cockpit does not also
hold durably, and the cockpit is the record. The double-homing the spec asked
for is real for approvals (dock queue + cockpit queue with history), activity
(20-row live slice + 300-row filterable buffer) and energy (dock System tab +
cockpit Overview). Navigation matches: two labelled sidebar groups, `?tab=` in
the query string so every tab is linkable, and both legacy routes redirecting.

Two of the §2 capability table's rows are **shape without content**: "senses
feed" and "session replay" are `SurfaceFrame`s whose bodies are the strings
"The sense feed lands here." and "Session replay lands here." (`CockpitTabs.tsx`,
the `TABS` record). That is not a build failure — §5 never assigned a task to
either — but a reader of §2 would expect a feed and finds a placeholder, so the
redesign is complete as specified and incomplete as promised.

**§3 — the degradation rule.** This is the strongest part of the build, and the
part most likely to survive. Making it mechanical worked: `SurfaceFrame` renders
the title row unconditionally and the children only on `ok`, so a task
*cannot* forget `offline`, and `offline` vs `absent` is kept distinct all the
way to the chip wording ("not configured" + "needs …" versus the verbatim error
+ downtime). The "no chart of zeros" rule is tested by name in `Dock.test.tsx`.
Choosing "with no backend running" as the primary end-to-end observable is what
makes this hold rather than rot — every one of `check.sh`'s ~40 assertions runs
against a dead backend.

The rule is **not yet true of the whole app**, only of the surfaces the redesign
touched. `App.tsx` still polls `/savings` on its own 30 s timer ending in
`.catch(() => {})` — the exact pattern §3 forbids — beside the `savings` source
that polls the same data properly. `pages/AgentsPage.tsx`,
`pages/DataSourcesPage.tsx` and the whole `components/Desktop/` tree are
untouched, each with its own intervals and swallowed catches. The redesign never
claimed them; it is worth being explicit that "every surface" currently means
"every surface in the shell".

**§4 — the customization seam.** Built, and built honestly. All three files
exist and are real data, `README-ui.md` states the closed-vocabulary ceiling in
the spec's own terms, and the settings page is a validator rather than the
drag-and-drop editor §4 explicitly refused. The safety property is not a claim —
it is enforced twice over, once by the name lookup and once by the tag
allowlist, and asserted end to end by `check.sh` feeding `<script>alert(1)</script>`
through a live turn and reading it back as text.

Where it falls short of its own intent: **the seam has no data behind it.** P1
built a data model store with atomic RFC-6902 patching and proved the
round-trip, but nothing in the app seeds or patches it. The one shipped authored
page is therefore a layout demonstration whose every number is an em-dash.
That is the single largest gap between the built product and the redesign's
stated shape — the *format* half of "human-editable is the goal" is finished
while the *content* half has no producer.

**Against the owner's wider surface design notes** (private, outside this repo;
readable from this environment and consulted for this audit): the generative-UI
direction they describe — declarative JSON panels over a component catalog the
owner can edit, with "customize" meaning "edit catalog/theme JSON" — is exactly
what B5 and P1–P4 deliver, and the gap those notes identify ("every
generative-UI toolkit still assumes a developer defines the catalog") is not
closed here so much as *stated*: §4's ceiling paragraph and `README-ui.md` both
say plainly that a new widget type is a reviewed code change. That honesty is
the right answer for this layer.

Three intents from those notes are not met by this build, all for the same
reason — **the event-stream seam is stubbed, not connected**:

* Avatar state is derived locally from app data (`useAvatarState`) rather than
  received as a state snapshot/delta over a gateway socket. Correct for Layer 1
  and explicitly what B3 specified, but it means the orb reflects this tab, not
  the system.
* The notification pass-through for a gateway `CUSTOM` frame exists and is
  tested (`notifications.ts`, `fromGateway`) and has no producer — no client
  for that socket exists in this app.
* The data model that would drive authored pages is exactly what a state
  snapshot/delta stream would seed and patch. Its absence (finding 1) and the
  absence of that client are the same gap seen from two sides.

Also worth recording plainly: those notes describe a surface that owns *desktop*
notifications. B7 deliberately raises none, and no `Notification` API call
exists anywhere in `src/`. That is the correct boundary for a web frontend —
but it means this layer is not that surface, and nothing here should be read as
having delivered it.

## What a follow-up pass should fix, in order

1. **Seed and patch `lib/a2ui/model.ts`.** Nothing calls `modelStore.seed` or
   `.patch`, so every `{path}` binding in every authored page resolves to a
   dash and P1's whole mechanism is inert in the product. Until there is a
   producer — a snapshot poll, or the event-stream client — the authored-page
   layer is a demo. Highest value per line of the whole list.
2. **Move `App.tsx`'s savings poll behind `useSource('savings')`.** It is a
   duplicate 30 s poll of data the registry already owns, and its
   `.catch(() => {})` is the precise anti-pattern §3 forbids, sitting in the
   file that mounts the shell.
3. **Finish B1's poll consolidation.** `Dock/SystemTab.tsx` still polls
   energy + telemetry every 3 s and `StatusRibbon.tsx` still polls managed
   agents every 30 s, both outside the registry. Adding `energy` and `agents`
   sources would delete both `useEffect`s and give each surface a real state
   instead of a `null` fallback.
4. **Give invariant 3 a test.** Nothing asserts the layout and pages fetches are
   not issued during module evaluation. A unit test that imports
   `lib/surfaces.ts` with a spying `fetch` and asserts zero calls before the
   first `subscribe` would pin the half of the invariant that is currently only
   structural.
5. **Build the Senses and Replay tabs, or say in `REDESIGN.md` §2 that they are
   reserved.** Two of the eleven capability rows are placeholder strings; a
   reader of the spec cannot currently tell that from the spec.
6. **Widen the invariant-1 assertion.** `check.sh` compares tab keys and dock
   tab strings under `?ui=off`; snapshotting `document.body.innerHTML` against a
   build with no `ui.json` and no `pages/` would make "identical DOM" mean what
   §7 says it means.
7. **Decide what `?ui=off` does to the catalog.** It is Layer 1 by B5's design,
   so a served `a2ui-catalog.json` survives the kill switch and a bad one cannot
   be disabled from the URL. Either gate it too, or state the asymmetry in
   `README-ui.md` next to the ceiling paragraph.
8. **Either wire a client for the gateway notification frame or drop the
   branch.** `fromGateway` is dead code in this repo today — tested, correct,
   and unreachable. Dead code that looks live is a future reader's trap.
