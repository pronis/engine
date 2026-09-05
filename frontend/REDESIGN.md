# Frontend redesign — one shell, two layers

The chat app grew a surface at a time: a pulse bar, a floating approvals bell, a
right-hand energy panel, an energy page called "Dashboard", a log page. Each one
polls its own endpoint, swallows its own errors, and lives wherever there was
room. Meanwhile the capabilities built around this app — an avatar with a state
ring, generative UI blocks an assistant turn can carry, a run ledger, a sense
feed, session replay, whole dashboard pages a local model authors — have no place
to live in it at all.

This spec designs one coherent shell for all of it, in **two layers**:

* **Layer 1 — the baseline.** Plain hardcoded React components, one per surface,
  each slid into its right place. Always works. No owner-facing customization.
  Built as seven small independently-shippable tasks, **B1–B7**.
* **Layer 2 — authored pages.** Declarative JSON pages a model (or a human with
  a text editor) writes, over a closed component catalog, layered on top. This is
  the deliberately experimental surface. Built as **P1–P4**.

The hard constraint between them: **Layer 1 must stay fully usable when Layer 2
is absent, disabled, or broken.** Layer 2 loads after first paint, can only add
and reorder, and can never remove a baseline surface. §7 states that as testable
invariants.

Sections 5 and 6 are the task set. Each task names the files it touches and the
observable that proves it, and is sized to ship on its own.

---

## 1. What is here today

```
Layout.tsx
├── SystemPulse            fixed 3px bar, top          ← returns null when the API is down
├── ApprovalBell           fixed floating, top-right   ← dropdown only, no history
├── health banner          shown only when unreachable
├── Sidebar                260px: conversations + 7 flat nav items
└── <Outlet/>
    ├── /              ChatPage    → ChatArea + optional SystemPanel (280px, energy/cost)
    ├── /dashboard     DashboardPage  → EnergyDashboard, CostComparison, TraceDebugger
    ├── /logs          LogsPage       → in-memory log lines
    ├── /agents, /data-sources, /settings, /get-started
```

Live data reaches it three ways: **SSE** for a chat turn (`lib/sse.ts`, consumed
by `InputArea.tsx`), a **WebSocket** on `/v1/agents/events` for agent events
(`lib/useAgentEvents.ts`), and **polling** for everything else — approvals 10 s,
savings 30 s, health 30 s, running agents 30 s, energy 3 s, each its own
`useEffect` with its own `.catch(() => {})`.

Four problems this redesign exists to fix:

1. **Failure is invisible.** Every poll swallows its error. `SystemPulse` — the
   one element always on screen — returns `null` exactly when the backend is
   unreachable, so the app looks calm while it is blind. A surface that cannot
   reach its source must say so, not go quiet.
2. **No hierarchy.** Seven equal nav items, one of which ("Dashboard") is an
   energy chart and another of which ("Logs") is a text buffer.
3. **No home for the live surfaces.** Approvals are a dropdown with no history.
   Activity, ledger, senses and replay have nowhere at all.
4. **Nothing is customizable without a code change.** Every layout decision is a
   JSX literal.

---

## 2. The shape

```
┌ status ribbon ─────────────────────────────────────── [chips] ─ (avatar) ─┐
├──────────────┬──────────────────────────────────────┬────────────────────┤
│ sidebar      │  <Outlet/>                           │  dock (collapsible)│
│              │                                      │  ┌──────────────┐  │
│ conversations│  /          chat thread              │  │   avatar     │  │
│              │             ├ generative UI blocks   │  └──────────────┘  │
│ ── Work ──   │             ├ voice preview          │  Now | Appr | Sys  │
│  Chat        │             └ composer               │                    │
│  Agents      │                                      │  live activity     │
│  Data Sources│  /cockpit   Overview | Activity |    │  pending approvals │
│ ── System ── │             Approvals | Senses |     │  energy / cost     │
│  Cockpit     │             Replay  (+ authored)     │                    │
│  Settings    │                                      │                    │
│  Get Started │  /agents /data-sources /settings ... │                    │
└──────────────┴──────────────────────────────────────┴────────────────────┘
```

**Three zones, one rule each.**

* **The ribbon** is *state*: is anything running, is anything impaired, what is
  the assistant doing. Always rendered — it has the most to say when things are
  worst.
* **The dock** is *now*: what is happening this minute, alongside the
  conversation. Ephemeral, collapsible, never load-bearing.
* **The cockpit** is *the record*: the durable, scrollable, historical form of
  everything the dock shows a live slice of.

Nothing appears in only one of the dock and the cockpit if it has both a live and
a durable form. Approvals, activity and energy each appear twice, deliberately —
the dock slice answers "now?", the cockpit tab answers "what happened?".

### Where each capability lives

| capability | home | live/durable |
|---|---|---|
| avatar (orb + state ring) | ribbon (small) and dock head (large); click → `/cockpit` | live |
| generative UI blocks | **inline in the chat thread**, inside the assistant turn that produced them | live |
| activity (runs, steps, tool calls) | dock "Now" · cockpit "Activity" (absorbs `/logs`) | both |
| voice transcript preview | above the composer in `ChatArea` | live |
| notifications | toast (transient) · dock "Now" feed · unread count on the ribbon | both |
| approvals | dock "Approvals" · cockpit "Approvals" | both |
| energy / cost / savings | dock "System" · cockpit "Overview" (absorbs `/dashboard`) | both |
| run ledger | cockpit "Overview" | durable |
| senses feed | cockpit "Senses" | both |
| session replay | cockpit "Replay" | durable |
| impairment | ribbon chips · cockpit "Overview" full strip | live |
| customization | Settings → "Interface" (Layer 2 only) | — |

### Navigation

Sidebar bottom nav becomes two labelled groups:

* **Work** — Chat `/`, Agents `/agents`, Data Sources `/data-sources`
* **System** — Cockpit `/cockpit`, Settings `/settings`, Get Started `/get-started`

`/dashboard` and `/logs` stay as routes but redirect to `/cockpit?tab=overview`
and `/cockpit?tab=activity`, so existing deep links (`lib/deep-link.ts`, the
Tauri overlay, the command palette) keep working. The cockpit's active tab lives
in the query string, not in state, so any tab is linkable.

---

## 3. The degradation rule

**Every surface renders in all four of its states. None of them is "nothing".**

| state | meaning | what the user sees |
|---|---|---|
| `ok` | data | the data |
| `empty` | source reachable, nothing to show yet | "Nothing yet." plus the one sentence saying what would put something here |
| `offline` | source configured but unreachable right now | a chip: source name, how long it has been down, a link to where it is fixed |
| `absent` | source not configured in this install | a chip: "not configured", and what configuring it would need |

`offline` and `absent` are different answers and must never be collapsed into
one. "The gateway is down" and "you never set up a gateway" send the user to
different places.

Forbidden, everywhere, in both layers: hiding a surface because its data is
missing; rendering an empty container; `catch {}` with no state change.

### The mechanism — `lib/sources.ts`

One registry makes the rule mechanical instead of a convention someone
remembers.

```ts
export type SourceState = 'ok' | 'empty' | 'offline' | 'absent';

export interface SourceStatus {
  id: string;            // 'api' | 'agents-ws' | 'speech' | 'approvals' | 'gateway' | ...
  label: string;         // 'OpenJarvis backend'
  state: SourceState;
  since: number;         // ms epoch of the last transition
  detail?: string;       // the error, verbatim, never paraphrased
  fix?: string;          // route to the place it is configured, e.g. '/settings'
}
```

* `SOURCES` — a hardcoded array of `{ id, label, probe, fix, configured }`.
  `configured` returning false is what produces `absent` rather than `offline`.
* `useSource(id)` — subscribes a component to one source. **One poll loop per
  source id, shared across every consumer**, replacing today's five independent
  `setInterval`s (`Layout`, `SystemPulse`, `ApprovalBell`, `SystemPanel`,
  `ChatArea`).
* `useSourceRegistry()` — every status, for the ribbon chips and the cockpit
  strip. A surface that is `ok` contributes no chip; everything else does.

### `components/SurfaceFrame.tsx`

Every surface in both layers renders inside it:

```tsx
<SurfaceFrame source="approvals" title="Approvals" empty="Nothing waiting.">
  {…}
</SurfaceFrame>
```

It renders the title row always, the children only on `ok`, and the honest
placeholder otherwise. This is the component that makes §3 enforceable: a task
that forgets to handle `offline` cannot, because the frame handles it.

---

## 4. The customization seam

The principle is **human-editable is the goal — what a human can edit, the AI
can edit.** So every customization point is a data file a person can open in a
text editor, sitting on top of a hardcoded default that works without it. Nothing
that can be customized requires a code change; nothing that requires a code
change pretends to be customizable.

Three files, in order of how much they can change:

1. **`frontend/public/ui.json` — the layout.** Which surfaces exist, their order,
   which dock tab or cockpit tab each lives in, which are hidden. Merged over the
   hardcoded slot registry in `lib/surfaces.ts`. Layer 2, task P2.
2. **`frontend/public/a2ui-catalog.json` — the vocabulary.** Component name →
   `{ tag, class, text, attrs, each }` rules. Editing a rule reshapes every
   generated block and every authored page with no code change. Shipped in Layer
   1 with task B5, because the chat renderer needs it.
3. **`frontend/public/pages/*.json` — authored pages.** Whole cockpit tabs in the
   nested declarative format. Layer 2, task P3.

**The honest ceiling, stated plainly:** the catalog is a *closed* vocabulary, and
that is the safety property, not a limitation to work around. A page or a block
can only use component names the catalog already defines. A genuinely new widget
type is a catalog-and-renderer change — a small code change, reviewed — never
something the JSON can invent. No executable code ever reaches the renderer: no
`eval`, no `innerHTML`, no JSX-in-data. Every value lands as text or a `data-*`
attribute. This is what lets untrusted model output and untrusted connector
content flow into the same renderer.

Where the owner meets it: **Settings → Interface** (task P4) shows the current
contents of `ui.json` and the catalog, validates a pasted replacement, and offers
"reset to default". Not a visual editor — JSON that is genuinely simple is
enough, and a drag-and-drop editor would be a second authoring format for the
model to fail at.

---

## 5. Layer 1 — the baseline (tasks B1–B7)

Order matters only in that **B1 comes first**; B2–B7 are independent of each
other. Every task ends with `frontend/check.sh` (B1's deliverable) passing.

---

### B1 — The shell: ribbon, source registry, cockpit route

The spine everything else plugs into.

**Build**

* `lib/sources.ts` — the registry, `useSource`, `useSourceRegistry` (§3). Initial
  sources: `api` (`checkHealth`), `agents-ws` (the `useAgentEvents` socket's open
  state), `approvals` (`fetchPendingApprovals`), `speech` (`fetchSpeechHealth`),
  `savings` (`fetchSavings`), `gateway` (`VITE_AGUI_URL`; unset ⇒ `absent`, which
  is the default in this repo).
* `components/SurfaceFrame.tsx` — the four-state frame (§3).
* `components/StatusRibbon.tsx` — replaces `SystemPulse.tsx`. Keeps the three
  pulse states (idle / inferencing / agent-active) and **always renders**; adds
  the impairment chips from `useSourceRegistry()` and reserves the right-hand
  slot the avatar (B3) will fill. Deletes the `if (apiReachable === false) return
  null` branch and the standalone health banner in `Layout.tsx` — the banner's
  content becomes the `api` source's chip.
* `lib/surfaces.ts` — the hardcoded slot registry: an array of
  `{ id, title, zone: 'dock' | 'cockpit', tab, order, optional }`. Layer 1 reads
  it as a constant. It exists now so P2 has something to merge over later.
* `pages/CockpitPage.tsx` + `components/Cockpit/CockpitTabs.tsx` — the route with
  five empty-but-honest tabs (Overview, Activity, Approvals, Senses, Replay),
  active tab from `?tab=`, each tab a `SurfaceFrame`.
* `App.tsx` — add `/cockpit`; make `/dashboard` and `/logs` redirect.
* `components/Sidebar/Sidebar.tsx` — the two nav groups (§2).
* `frontend/check.sh` — build, serve `dist` on a free port, drive
  `chrome-headless-shell` over CDP, assert DOM, screenshot into `$TMPDIR`. Run
  with `DISPLAY`/`WAYLAND_DISPLAY` unset. This is the gate every B and P task
  quotes.

**Degrades:** this task *is* the degradation machinery. With no backend at all
the shell renders, the ribbon shows an `api` chip reading "OpenJarvis backend —
unreachable", and every cockpit tab shows its own state.

**Observable**

* `lib/sources.test.ts` — a fake probe driving one source through
  `ok → offline → ok`; asserts a single shared interval for two subscribers.
* `SurfaceFrame` via `renderToStaticMarkup` in all four states: the title is in
  the markup every time, the children only on `ok`, `detail` is present verbatim
  on `offline`.
* `frontend/check.sh` **with no backend running**: the page renders, the ribbon
  element exists and is non-empty, `/cockpit` shows five tab headers, and the
  screenshot is non-blank.

---

### B2 — The dock: Now / Approvals / System

Collapses three floating widgets into one panel.

**Build**

* `components/Dock/Dock.tsx` — right-hand collapsible panel, 300px, three tabs.
  Reuses the existing ⌘/Ctrl+I binding in `App.tsx`; collapsed state persists in
  the store next to `systemPanelOpen`.
* `components/Dock/SystemTab.tsx` — today's `Chat/SystemPanel.tsx` content
  (energy, cost, savings) moved in behind a `SurfaceFrame`. `SystemPanel.tsx` is
  deleted; `ChatPage.tsx` stops rendering it.
* `components/Dock/ApprovalsTab.tsx` — today's `ApprovalBell.tsx` dropdown body
  moved in. The bell itself becomes a count on the ribbon that opens this tab.
  The approve/deny calls (`approveAction` / `denyAction`) are unchanged.
* `components/Cockpit/OverviewTab.tsx` — the full impairment strip plus
  `Dashboard/EnergyDashboard`, `Dashboard/CostComparison`, `Dashboard/TraceDebugger`
  moved from `pages/DashboardPage.tsx`, which is deleted.
* `components/Cockpit/ApprovalsTab.tsx` — the same list with history and no
  height cap.

**Degrades:** the `savings` source `offline` ⇒ the System tab shows a chip, not a
zeroed chart — a chart of zeros is a lie. `approvals` `offline` ⇒ the ribbon
count is replaced by a chip, so a hidden queue never reads as an empty one.

**Observable**

* `renderToStaticMarkup` of each dock tab with a mocked store: `ok` shows values,
  `offline` shows the chip and *no* numeric zeros.
* `check.sh`: with no backend, the dock opens, all three tab headers render, and
  each panel body carries its placeholder; `/dashboard` lands on
  `/cockpit?tab=overview`.

---

### B3 — Avatar, and click-to-cockpit

**Build**

* `components/Avatar/AvatarOrb.tsx` — a dark orb inside a state-coloured glowing
  ring, drawn with CSS and one canvas, no external asset. Five states with fixed
  colours: idle/listening teal, thinking violet, speaking amber, warning red,
  offline grey. A state label under it.
* `components/Avatar/useAvatarState.ts` — derives the state from data already in
  the app: `streamState.isStreaming` ⇒ thinking; TTS playing (`Chat/AudioPlayer`)
  ⇒ speaking; `useSpeech` recording ⇒ listening; any source `offline` ⇒ warning;
  `api` offline ⇒ offline. One pure function `avatarStateFrom(inputs)` so the
  mapping is testable without a DOM.
* Mounted twice: small in `StatusRibbon`, large at the head of the `Dock`. Both
  are buttons; clicking either navigates to `/cockpit`.

**Degrades:** with every source down the orb renders in grey `offline` with its
label — it never disappears and never freezes mid-animation. It needs no network
of its own.

**Observable**

* `avatarStateFrom` unit table: each input combination → expected state, with
  priority (offline > warning > speaking > listening > thinking > idle) asserted.
* `renderToStaticMarkup`: the ring element carries `data-avatar-state`.
* `check.sh` with no backend: the orb is in the DOM with `data-avatar-state="offline"`,
  a CDP click on it lands on `/cockpit`, screenshot non-blank.

---

### B4 — Activity: the live slice and the record

**Build**

* `lib/activity.ts` — one normalizer turning the three existing event shapes
  (`useAgentEvents` frames, the SSE tool-call events parsed in `InputArea.tsx`,
  and the store's `logEntries`) into one `ActivityRow`
  `{ id, kind, label, detail, ts, status }`. Pure, testable, no React.
* Store: an `activity: ActivityRow[]` ring buffer capped at 300, replacing the
  ad-hoc `logEntries` growth. A row **grows in place** by id — a tool call goes
  from its arguments to its truncated result on the same row rather than emitting
  two rows.
* `components/Dock/NowTab.tsx` — the last ~20 rows, live.
* `components/Cockpit/ActivityTab.tsx` — the full buffer, filterable by kind,
  with the Copy-All and Clear controls moved over from `pages/LogsPage.tsx`,
  which is deleted.

**Degrades:** `agents-ws` `offline` ⇒ the rows already collected stay on screen
under a chip saying the stream dropped and when — history is never cleared by a
disconnect. A reconnect resumes appending.

**Observable**

* `lib/activity.test.ts`: a fixed event sequence → the expected row list; the
  same tool-call id appearing twice produces one row, amended.
* `renderToStaticMarkup` of `ActivityTab` with rows + an `offline` source: rows
  and chip both present.
* `check.sh`: `/cockpit?tab=activity` renders the frame with no backend.

---

### B5 — Generative UI blocks, inline in the chat

The placement question, settled: **the blocks render in this app's own chat
thread** (decision D1, §8), over the shared declarative format and the shared
catalog file.

**Build**

* `frontend/public/a2ui-catalog.json` — the component vocabulary, served as data,
  the same rule shape used by the external renderer: `{ tag, class, text, attrs,
  each }` per component name.
* `lib/a2ui/catalog.ts` — fetch + validate the catalog once; a hardcoded minimal
  fallback so a missing file degrades to a usable vocabulary instead of nothing.
* `lib/a2ui/render.tsx` — the renderer. Walks `{ component, props, children }`,
  maps each node through the catalog to a plain element, sets values via text
  children and `data-*` only. **Never** `dangerouslySetInnerHTML`, never a
  component name resolved to a function from the payload. Every node is wrapped
  so that an unknown component, a malformed node, or a thrown render becomes a
  visible placeholder while every sibling still renders.
* `types/index.ts` — `ChatMessage.uiBlocks?: A2uiNode[]`.
* `lib/store.ts` — `updateLastAssistant` takes `uiBlocks`.
* `InputArea.tsx` — beside the existing `tool_call_start` branch in the SSE
  dispatch, handle an `event: ui` frame carrying `{ name: 'a2ui.panel', value }`
  and accumulate it into the turn.
* `components/Chat/MessageBubble.tsx` — render `message.uiBlocks` between the
  tool-call cards and the markdown body.

**Degrades:** a backend that never emits a `ui` frame changes nothing — this is
purely additive to the turn. A catalog file that fails to load falls back to the
built-in vocabulary and raises a chip. An unknown component renders
`a2ui-unknown`, not a blank turn.

**Observable**

* `lib/a2ui/render.test.tsx` via `renderToStaticMarkup`: a valid tree produces
  the expected tags and classes; a payload containing `<script>` and an
  `onclick` prop produces neither in the markup; an unknown component, a
  non-object node, and a `children` that is not an array each produce a
  placeholder with every valid sibling intact.
* A test asserting the renderer handles **every** component name present in the
  shipped `a2ui-catalog.json` — this is the guard against catalog drift.
* `check.sh`: a stubbed SSE turn carrying a `ui` frame becomes DOM inside the
  message bubble.

---

### B6 — Live voice transcript preview

**Build**

* `hooks/useSpeech.ts` — add an `interim: string` and an `elapsedMs` to the
  returned state, and a `partialSource` plug point: if a partial-transcript
  channel is configured it feeds `interim`; if not, `interim` stays empty and the
  preview shows the recording state instead. The engine has a
  `transcribe_stream` today but the server exposes only the one-shot
  `POST /v1/speech/transcribe`, so **this task must not depend on a streaming
  route** — it is the upgrade path, not the requirement.
* `components/Chat/TranscriptPreview.tsx` — a strip above the composer:
  recording (level dots + elapsed) → transcribing (spinner) → the final text
  **dropped into the composer as editable text**, never sent automatically.
* `components/Chat/InputArea.tsx` — mount it above the textarea.

**Degrades:** `speech` source `absent` ⇒ the strip does not mount at all and the
existing `MicButton` keeps its "Speech backend not configured" tooltip; `offline`
⇒ the strip mounts showing that chip so a failed transcription is never silent.
Denied microphone permission is its own message, distinct from a missing backend.

**Observable**

* `renderToStaticMarkup` of `TranscriptPreview` in each of idle / recording /
  transcribing / error: the elapsed counter and the error text appear where
  expected.
* A store test: a completed transcription lands in the composer draft and no
  message is sent.
* `check.sh` with no backend: the composer renders and no preview strip mounts.

---

### B7 — The notifications surface

**Build**

* `lib/notifications.ts` — one normalizer producing
  `{ id, level, title, body, ts, read, action? }` from the sources that already
  exist: a new pending approval, an agent entering `error`
  (`fetchErrorAgents`), a source transitioning to `offline`, a background run
  finishing. Plus a pass-through for a gateway `CUSTOM { name: 'notification' }`
  frame when a gateway is configured.
* Store: `notifications` (capped), `unreadCount`, `markRead`.
* Transient form: the existing `sonner` `Toaster` in `App.tsx` — one toast per
  new notification, at most one at a time, deduped by id.
* Durable form: a section at the top of the dock's Now tab, and an unread badge
  on the ribbon that opens it.
* No OS-level notification is raised from this app.

**Degrades:** every input is optional and independent — with no backend the feed
still shows the source-transition notifications the app generated itself, which
is the case where a notification matters most.

**Observable**

* `lib/notifications.test.ts`: each input shape → the expected notification; the
  same id twice produces one entry; a source flapping `offline → ok → offline`
  produces two entries, not one.
* `renderToStaticMarkup`: unread badge count matches the store.
* `check.sh` with no backend: within the render window an `api`-offline
  notification is in the feed.

---

## 6. Layer 2 — authored pages (tasks P1–P4)

Everything here is opt-in, loaded after first paint, and removable at runtime.

---

### P1 — Data-model bindings and `each`

Scales B5's renderer from a block to a page without changing its safety property.

**Build**

* `lib/a2ui/bind.ts` — `atPath(root, path)` and `bind(value, scope)`. A prop
  value of `{ "path": "/cpu/percent" }` resolves against the data model;
  `{ "path": "name" }` (no leading slash) resolves against the current item
  inside an enclosing `each`. An unresolved binding renders an em-dash with
  `data-unresolved`, never a crash and never a blank.
* `lib/a2ui/render.tsx` — a catalog rule may name `each`, the prop holding a
  data-model path; the node's children then render once per item in that array
  with the item as the new scope.
* `lib/a2ui/model.ts` — the data model store, seeded by a snapshot and patched by
  the RFC-6902 `replace`/`add`/`remove` subset. **Structure and data never share
  an object**: the authored page holds no live numbers, so it does not churn when
  a value ticks, and that is what makes "read the page back unchanged" true.
* Catalog gains the page-shaped entries: `page`, `section`, `statRow`, `stat`.

**Observable**

* `bind.test.ts`: absolute path, relative path inside `each`, missing key,
  path into a non-object — the last two produce the placeholder, not a throw.
* A render test: 3-item `each` produces 3 children with per-item values.
* Round-trip: the page JSON held by the app is byte-identical to what was fed in.

---

### P2 — `ui.json`: layout over the hardcoded registry

**Build**

* `lib/surfaces.ts` — add `loadLayout()`: fetch `/ui.json`, validate, merge over
  the hardcoded `SLOTS` array from B1. **Merge semantics, deliberately narrow:**
  reorder, retitle, move between tabs, and hide slots marked `optional: true`.
  Nothing else. An unknown slot id is ignored. A slot not marked optional cannot
  be hidden — the chat thread, the ribbon and the cockpit Overview tab are never
  removable.
* Failure handling: a missing file is silent and normal. A malformed file is
  **ignored entirely** — the baseline layout renders — and raises a `ui-config`
  chip on the ribbon naming the parse error verbatim.
* A kill switch: `?ui=off`, and a persisted `oj-ui-custom` setting, disable the
  whole custom layer.

**Observable**

* `surfaces.test.ts`: absent file → identical array to `SLOTS`; a valid file →
  the reordered array; a truncated/invalid file → identical to `SLOTS` plus an
  `offline` `ui-config` status; a file trying to hide a non-optional slot → that
  slot still present.
* `check.sh` run twice — once with a `ui.json` moving a surface, once with a
  deliberately corrupt one — asserting the move takes effect in the first and the
  baseline DOM is unchanged in the second.

---

### P3 — Authored pages as cockpit tabs

**Build**

* `frontend/public/pages/*.json` plus a `pages/index.json` listing them; each
  becomes an extra cockpit tab after the built-in five.
* `components/Cockpit/AuthoredTab.tsx` — renders one page through P1's renderer,
  inside a `SurfaceFrame`, inside the existing `components/ErrorBoundary.tsx`.
* Per-page isolation is the point: a page that throws shows an error card **in
  its own tab only**; the other tabs and the whole baseline are untouched.

**Observable**

* A render test over a deliberately broken page — an unknown component, a missing
  `{path}`, a bare string in `children` — asserting every valid sibling still
  renders and each bad node shows its placeholder.
* `check.sh`: a sample page renders as a tab; a page whose render throws leaves
  the other tabs interactive (CDP clicks one and asserts its content).

---

### P4 — The owner-facing seam: Settings → Interface

**Build**

* `pages/SettingsPage.tsx` — an "Interface" section showing the current `ui.json`
  and catalog, a validate-on-paste box reporting the first error with its JSON
  path, "reset to default" per file, and the custom-layer on/off switch from P2.
* A short `frontend/public/README-ui.md` next to the files: the format, the four
  catalog rule keys, and the closed-vocabulary ceiling from §4 stated in one
  paragraph.
* Explicitly not built: a visual/drag-drop editor.

**Observable**

* A validator unit test: valid input accepted; each malformed input reports a
  path, not a stack trace.
* `check.sh`: pasting a valid `ui.json` reshapes the DOM without a reload;
  "reset to default" restores the baseline DOM exactly.

---

## 7. The invariants between the layers

Tested in Layer 2's tasks; they are what "the baseline always works" means.

1. **Kill switch.** With `?ui=off`, the rendered baseline DOM is identical to the
   DOM with no custom files present at all.
2. **Additive only.** No custom file can remove a non-optional slot, change a
   route, or replace a baseline component.
3. **Late loading.** The custom layer is fetched after first paint. A file that
   never resolves cannot delay or blank the baseline.
4. **Isolation.** An authored page that throws is contained by its own error
   boundary; the cockpit's other tabs stay interactive.
5. **No new authority.** Layer 2 adds no network call, no storage, and no
   component the catalog does not already define.

---

## 8. Decisions

**D1 — Generative UI renders in this app's chat, not delegated to an external
surface.** *(the open question this spec was asked to settle)*

A generated block is part of an assistant turn — the table it produced, the card
it built. Its meaning is positional: rendered anywhere but inside the turn, the
reader loses the thing it belongs to. This app has the conversation, the history
and the branching; an external cockpit has a thin transcript at best. Delegating
would also invert the dependency — this app's own chat would need an external
process running to be complete, when the correct direction is that the external
process consumes this one. The duplication genuinely worth avoiding is a second
*format*, not a second renderer: two renderers over one declarative contract with
one shared catalog file is what a declarative contract is for. The accepted risk
is catalog drift, mitigated by B5's test that the renderer covers every name in
the shipped catalog and by unknown names degrading to a visible placeholder
rather than a crash.

**D2 — One format, one catalog, two renderers.** Nested `{component, props,
children}`, a separate data model with `{path}` bindings, a closed catalog. The
nested tree — rather than a flat id-keyed component map — because the author is a
small local model doing whole-page rewrites: the JSON nesting *is* the visual
nesting, there is no id namespace to keep consistent, no dangling child
reference to emit, and a re-print is deterministic. The flat model's advantage is
surgical per-id patching, which whole-page rewrites do not use.

**D3 — The cockpit absorbs Dashboard and Logs.** Both were surfaces looking for a
page. Their routes stay as redirects so no existing link breaks.

**D4 — One dock replaces three floating widgets.** The pulse bar, the approvals
bell and the energy panel each invented their own placement. One collapsible
panel with three tabs is one concept instead of three.

**D5 — Customization is data over a hardcoded default, never a code change.**
And the ceiling is stated rather than hidden: a new widget type is a catalog and
renderer change. Honest limits beat a seam that silently does nothing.

**D6 — The frontend gate is `frontend/check.sh`, run per task.** The repo's
`.conductor-check` stays Python-only; wiring a node build into it would make
every unrelated backend change depend on the node toolchain. Each B/P task runs
`check.sh` itself and quotes its closing line.

**D7 — Tests use `renderToStaticMarkup`, not a DOM library.** There is no jsdom
and no testing-library in this project, and the existing component test
(`pages/DataSourcesPage.lifecycle.test.tsx`) already uses server rendering with a
mocked store. Logic goes in pure functions under `lib/` and is tested directly;
markup is asserted as a string; anything needing real interaction goes to
`check.sh` over CDP.

**D8 — The primary end-to-end observable is "with no backend running".** Because
the degradation rule is the part most likely to rot, every task's `check.sh`
assertion runs against a dead backend. Proving the offline path is not an extra
test — it is the test.

### Not doing

A visual layout editor. A state-management change (zustand stays). A CSS
framework change (Tailwind v4 + the CSS variables in `index.css` stay). A
per-node surgical patch protocol for authored pages. OS-level notifications from
this app. Any surface that hides itself when its data is missing.
