#!/bin/sh
# The frontend gate: build, serve dist on a free port, drive chrome-headless-shell
# over CDP with no backend running, assert the DOM, screenshot into $TMPDIR.
# Every frontend task runs this and quotes its closing line.
set -eu
unset DISPLAY WAYLAND_DISPLAY
cd "$(dirname "$0")"
TMP="${TMPDIR:-/tmp}"
DIST="$TMP/oj-check-dist"
CHROME="${CHROME:-$(echo "$HOME"/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell | cut -d' ' -f1)}"
[ -x "$CHROME" ] || { echo "FAIL: chrome-headless-shell not found at $CHROME"; exit 1; }

node_modules/.bin/tsc -p tsconfig.json --noEmit
node_modules/.bin/vite build --outDir "$DIST" --emptyOutDir --logLevel warn

# Authored pages: the shipped System page plus a page whose file is cut off, so
# its tab must fail alone while every other tab stays clickable.
printf '%s' '{"pages":[{"id":"system","title":"System"},{"id":"broken","title":"Broken"}]}' > "$DIST/pages/index.json"
printf '%s' '{"component":"page","props":{"title":' > "$DIST/pages/broken.json"

# Twice: once with a ui.json that moves surfaces (the move must take effect),
# once with a corrupt one (the baseline must not change). Both runs also load
# ?ui=off and assert the kill switch renders the baseline exactly.
for UI_MODE in move corrupt; do
if [ "$UI_MODE" = move ]; then
  printf '%s' '{"slots":[{"id":"cockpit-replay","order":-1,"title":"Sessions"},{"id":"dock-system","order":-1}]}' > "$DIST/ui.json"
else
  printf '%s' '{"slots":[{"id":"cockpit-replay","order":-1' > "$DIST/ui.json"
fi
CHROME="$CHROME" DIST="$DIST" UI_MODE="$UI_MODE" SHOT="$TMP/oj-check-cockpit-$UI_MODE.png" node - <<'JS' || exit 1
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { spawn } = require('node:child_process');

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };
const freePort = () => new Promise((res) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// One stubbed turn: a model list so the composer enables, and a chat completion
// whose SSE carries a `ui` frame — a heading, a <script>-bearing text, an unknown
// component and an each-loop — so the renderer's DOM is asserted end to end.
const UI_FRAME = { name: 'a2ui.panel', value: { component: 'panel', children: [
  { component: 'heading', props: { text: 'Stubbed panel' } },
  { component: 'text', props: { text: '<script>alert(1)</script>', onclick: 'alert(2)' } },
  { component: 'widget' },
  { component: 'list', props: { each: [{ name: 'one' }, { name: 'two' }] }, children: [{ component: 'listItem', children: [{ component: 'badge', props: { text: { path: 'name' } } }] }] },
] } };
// the chat turn needs a reachable engine: the app holds a message sent while it is offline ("Waiting to send")
let healthUp = false;
// the cut-off chat: the model list is still on its way when the person presses Run again
let modelsHeld = false;
let lastChat = null;
const SSE_TURN = [
  `event: tool_call_start\ndata: ${JSON.stringify({ tool: 'video_generate', arguments: '{}' })}\n`,
  `event: tool_call_end\ndata: ${JSON.stringify({ tool: 'video_generate', success: true, latency: 296.1, result: '' })}\n`,
  `event: ui\ndata: ${JSON.stringify(UI_FRAME)}\n`,
  `data: ${JSON.stringify({ choices: [{ delta: { content: 'Here is the panel.' } }] })}\n`,
  `data: ${JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] })}\n`,
  'data: [DONE]\n',
].join('\n') + '\n';

// Static server with SPA fallback: /cockpit must land on index.html.
// Anything under /v1 or /health answers 503 so the app sees a dead backend, not the SPA shell —
// except the two routes the stubbed turn needs; /health stays 503 (every source reads offline) until the chat turn.
function serve(dist, port) {
  return new Promise((res) => {
    const srv = http.createServer((req, resp) => {
      const url = new URL(req.url, 'http://x');
      if (modelsHeld && url.pathname === '/v1/models') { const t = setInterval(() => { if (modelsHeld) return; clearInterval(t); resp.writeHead(200, { 'content-type': 'application/json' }); resp.end(JSON.stringify({ object: 'list', data: [{ id: 'stub-model', object: 'model', created: 0, owned_by: 'check' }] })); }, 50); return; }
      if (req.method === 'GET' && url.pathname === '/v1/models') { resp.writeHead(200, { 'content-type': 'application/json' }); resp.end(JSON.stringify({ object: 'list', data: [{ id: 'stub-model', object: 'model', created: 0, owned_by: 'check' }] })); return; }
      if (req.method === 'POST' && url.pathname === '/v1/chat/completions') { let body = ''; req.on('data', (d) => { body += d; }).on('end', () => { lastChat = JSON.parse(body); }); resp.writeHead(200, { 'content-type': 'text/event-stream' }); resp.end(SSE_TURN); return; }
      if (healthUp && req.method === 'GET' && url.pathname === '/health') { resp.writeHead(200, { 'content-type': 'application/json' }); resp.end('{"status":"ok"}'); return; }
      if (/^\/(v1|health|api)(\/|$)/.test(url.pathname)) { resp.writeHead(503); resp.end(); return; }
      let file = path.join(dist, url.pathname);
      if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist, 'index.html');
      resp.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream' });
      fs.createReadStream(file).pipe(resp);
    });
    srv.listen(port, '127.0.0.1', () => res(srv));
  });
}

class Cdp {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); this.events = []; ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id) { const p = this.pending.get(msg.id); this.pending.delete(msg.id); msg.error ? p.reject(new Error(msg.error.message)) : p.resolve(msg.result); } else this.events.push(msg); }; }
  send(method, params = {}) { const id = ++this.id; this.ws.send(JSON.stringify({ id, method, params })); return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject })); }
  async eval(expression) { const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text); return r.result.value; }
  async goto(url) { await this.send('Page.navigate', { url }); for (let i = 0; i < 100; i++) { if (this.events.some((e) => e.method === 'Page.loadEventFired')) break; await sleep(100); } this.events = []; await sleep(2500); }
}

(async () => {
  const [port, cdpPort] = [await freePort(), await freePort()];
  const srv = await serve(process.env.DIST, port);
  const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || '/tmp', 'oj-chrome-'));
  const chrome = spawn('setpriv', ['--pdeathsig', 'KILL', '--', process.env.CHROME,
    '--headless=old', '--no-sandbox', '--disable-crash-reporter', '--ozone-platform=headless',
    // no WebGL in the app: emulating a GPU on the processor (SwiftShader) took 7 minutes, this takes 1
    '--disable-gpu', '--hide-scrollbars',
    '--window-size=1280,900', `--user-data-dir=${profile}`, `--remote-debugging-port=${cdpPort}`, 'about:blank',
  ], { stdio: 'ignore' });
  // a run stopped from outside takes its browser along (one left behind held 11 cores for 79 minutes, 2026-12-29)
  process.on('exit', () => chrome.kill('SIGKILL'));
  for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(sig, () => process.exit(130));
  const fail = (msg) => { console.log(`FAIL: ${msg}`); process.exitCode = 1; };
  try {
    let targets = [];
    for (let i = 0; i < 100 && !targets.length; i++) {
      await sleep(200);
      try { targets = (await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json()).filter((t) => t.type === 'page'); } catch {}
    }
    if (!targets.length) return fail('chrome never exposed a page target');
    const ws = new WebSocket(targets[0].webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    const cdp = new Cdp(ws);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');

    await cdp.goto(`http://127.0.0.1:${port}/`);
    // The first-visit opt-in modal would cover the shell in the screenshots.
    await cdp.eval(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'No Thanks')?.click()`);
    await sleep(300);
    const ribbon = await cdp.eval(`(document.querySelector('[data-ribbon]')?.textContent || '').trim()`);
    if (!ribbon) return fail('no non-empty [data-ribbon] element on /');
    const apiChip = await cdp.eval(`!!document.querySelector('[data-source-chip="api"][data-state="offline"]')`);
    if (!apiChip) return fail(`ribbon carries no offline api chip with the backend down (ribbon text: ${JSON.stringify(ribbon)})`);

    // The dock: open (or opened by its toggle), three tab headers, each body an honest placeholder.
    let dockOpen = await cdp.eval(`document.querySelector('[data-dock]')?.getAttribute('data-open')`);
    if (dockOpen !== 'true') {
      await cdp.eval(`document.querySelector('[data-dock-toggle]')?.click()`);
      await sleep(300);
      dockOpen = await cdp.eval(`document.querySelector('[data-dock]')?.getAttribute('data-open')`);
    }
    if (dockOpen !== 'true') return fail(`dock did not open (data-open=${dockOpen})`);
    const dockTabs = await cdp.eval(`[...document.querySelectorAll('[data-dock-tab]')].map((e) => e.getAttribute('data-dock-tab'))`);
    if (dockTabs.length !== 3) return fail(`expected 3 dock tab headers, got ${JSON.stringify(dockTabs)}`);
    const dockBodies = {};
    for (const tab of dockTabs) {
      await cdp.eval(`document.querySelector('[data-dock-tab="${tab}"]').click()`);
      await sleep(300);
      const body = await cdp.eval(`(() => { const f = document.querySelector('[data-dock-body] [data-surface]'); return f ? { state: f.getAttribute('data-state'), text: f.textContent.trim() } : null; })()`);
      if (!body || !body.text) return fail(`dock tab ${tab} renders no [data-surface] body`);
      if (body.state === 'ok') return fail(`dock tab ${tab} claims ok with the backend down`);
      dockBodies[tab] = body.state;
    }
    if (await cdp.eval(`!!document.querySelector('[data-approvals-count]')`)) return fail('ribbon shows an approvals count while the approvals source is down');
    // Notifications: no api-offline entry while the backend has never answered (an engine still starting is no
    // outage, sourceNoticesReady, dd006649), and no unread badge for one.
    await cdp.eval(`document.querySelector('[data-dock-tab="now"]').click()`);
    await sleep(300);
    if (await cdp.eval(`!!document.querySelector('[data-notification^="source:api:offline:"]')`)) return fail('an api-offline notification fired before the backend ever answered');
    const badge = await cdp.eval(`document.querySelector('[data-ribbon] [data-notifications-unread]')?.textContent.trim() || '0'`);
    if (badge !== '0') return fail(`ribbon counts ${badge} unread notifications with nothing in the feed`);
    const approvalsChip = await cdp.eval(`!!document.querySelector('[data-source-chip="approvals"]')`);
    if (!approvalsChip) return fail('ribbon carries no approvals chip with the backend down');
    // The avatar: both orbs in the DOM, grey offline with no backend, and a real click on the ribbon one opens the cockpit.
    const orbs = await cdp.eval(`[...document.querySelectorAll('[data-avatar-ring]')].map((e) => e.getAttribute('data-avatar-state'))`);
    if (orbs.length !== 2) return fail(`expected 2 avatar orbs (ribbon + dock), got ${JSON.stringify(orbs)}`);
    if (!orbs.every((s) => s === 'offline')) return fail(`avatar not offline with the backend down: ${JSON.stringify(orbs)}`);
    const dockShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(process.env.SHOT.replace('cockpit', 'dock'), Buffer.from(dockShot.data, 'base64'));

    // the open dock shows the large avatar on a wide screen and hides the ribbon's, so click the one on screen
    const orbBox = await cdp.eval(`(() => { const r = [...document.querySelectorAll('[data-avatar-state="offline"]')].map((e) => e.getBoundingClientRect()).find((b) => b.width > 0); return r ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null; })()`);
    if (!orbBox) return fail('no avatar on screen to click');
    // a fresh profile is offered the sharing choices once (offerAnalyticsChoice); its backdrop would take a real click
    await cdp.eval(`document.querySelector('[aria-label="Close sharing choices"]')?.click()`);
    await sleep(200);
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) await cdp.send('Input.dispatchMouseEvent', { type, x: orbBox.x, y: orbBox.y, button: type === 'mouseMoved' ? 'none' : 'left', clickCount: type === 'mouseMoved' ? 0 : 1 });
    await sleep(500);
    const afterClick = await cdp.eval(`location.pathname`);
    if (afterClick !== '/cockpit') return fail(`clicking the avatar landed on ${afterClick}, expected /cockpit`);

    await cdp.goto(`http://127.0.0.1:${port}/dashboard`);
    const landed = await cdp.eval(`location.pathname + location.search`);
    if (landed !== '/cockpit?tab=overview') return fail(`/dashboard landed on ${landed}, expected /cockpit?tab=overview`);
    const strip = await cdp.eval(`document.querySelectorAll('[data-impairment-strip] [data-source-chip]').length`);
    if (!strip) return fail('overview tab has no impairment strip chips');

    await cdp.goto(`http://127.0.0.1:${port}/cockpit`);
    const tabs = await cdp.eval(`[...document.querySelectorAll('[data-cockpit-tab]:not([data-authored-tab])')].map((e) => e.textContent.trim())`);
    if (tabs.length !== 5) return fail(`expected 5 built-in cockpit tab headers, got ${JSON.stringify(tabs)}`);
    const frame = await cdp.eval(`document.querySelector('[data-surface]')?.getAttribute('data-state')`);
    if (!frame) return fail('no [data-surface] frame on /cockpit');
    // The layout file: the layout-bearing DOM under ui.json versus under ?ui=off.
    const layoutDom = () => cdp.eval(`({ cockpit: [...document.querySelectorAll('[data-cockpit-tab]:not([data-authored-tab])')].map((e) => e.outerHTML).join(''), dock: [...document.querySelectorAll('[data-dock-tab]')].map((e) => e.getAttribute('data-dock-tab') + ':' + e.textContent.trim()).join(','), chip: document.querySelector('[data-source-chip="ui-config"]')?.getAttribute('title') ?? document.querySelector('[data-source-chip="ui-config"] [title]')?.getAttribute('title') ?? null })`);
    const custom = await layoutDom();
    await cdp.goto(`http://127.0.0.1:${port}/cockpit?ui=off`);
    const off = await layoutDom();
    const offTabs = await cdp.eval(`[...document.querySelectorAll('[data-cockpit-tab]')].map((e) => e.getAttribute('data-cockpit-tab'))`);
    if (offTabs.join('/') !== 'overview/activity/approvals/senses/replay') return fail(`?ui=off did not render the baseline tabs (authored pages must be gone too): ${offTabs.join('/')}`);
    if (off.dock !== 'now:Now,approvals:Approvals,system:System') return fail(`?ui=off did not render the baseline dock tabs: ${off.dock}`);
    if (off.chip !== null) return fail('?ui=off still raised a ui-config chip');
    let layout;
    if (process.env.UI_MODE === 'move') {
      if (tabs.join('/') !== 'Sessions/Overview/Activity/Approvals/Senses') return fail(`ui.json move did not take effect: ${tabs.join('/')}`);
      if (custom.dock !== 'system:System,now:Now,approvals:Approvals') return fail(`ui.json dock move did not take effect: ${custom.dock}`);
      if (custom.chip !== null) return fail(`a valid ui.json raised a chip: ${custom.chip}`);
      layout = `moved -> tabs ${tabs.join('/')}, dock ${custom.dock}; ?ui=off -> baseline`;
    } else {
      if (custom.cockpit !== off.cockpit || custom.dock !== off.dock) return fail(`corrupt ui.json changed the baseline DOM: ${JSON.stringify({ custom, off })}`);
      if (!custom.chip) return fail('corrupt ui.json raised no ui-config chip on the ribbon');
      layout = `corrupt -> baseline DOM unchanged, chip ${JSON.stringify(custom.chip)}`;
    }
    // Settings → Interface: both files shown as held; a bad paste names its path, not a stack; a valid paste
    // reshapes the dock with no reload; reset restores the DOM the file gave — the baseline exactly when the file is corrupt.
    await cdp.goto(`http://127.0.0.1:${port}/settings`);
    await cdp.eval(`window.__ojSameDocument = 1`);
    const dockNow = () => cdp.eval(`[...document.querySelectorAll('[data-dock-tab]')].map((e) => e.getAttribute('data-dock-tab') + ':' + e.textContent.trim()).join(',')`);
    const chipNow = () => cdp.eval(`!!document.querySelector('[data-source-chip="ui-config"]')`);
    if (await dockNow() !== custom.dock) return fail(`settings page dock differs from the cockpit's: ${await dockNow()} vs ${custom.dock}`);
    const shown = await cdp.eval(`(() => { try { return { layout: JSON.parse(document.querySelector('[data-ui-current="layout"]').textContent), catalog: JSON.parse(document.querySelector('[data-ui-current="catalog"]').textContent), on: document.querySelector('[data-ui-custom-switch]')?.getAttribute('data-on') }; } catch (e) { return { error: String(e) }; } })()`);
    if (shown.layout?.slots?.length !== 8 || !shown.catalog?.stat || shown.on !== 'true') return fail(`Settings → Interface does not show the files as held: ${JSON.stringify(shown).slice(0, 300)}`);
    const paste = async (kind, text) => {
      await cdp.eval(`(() => { const ta = document.querySelector('[data-ui-paste="${kind}"]'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, ${JSON.stringify(text)}); ta.dispatchEvent(new Event('input', { bubbles: true })); })()`);
      await sleep(200);
      return cdp.eval(`(() => { const r = document.querySelector('[data-ui-result="${kind}"]'); return { ok: r.getAttribute('data-ok'), text: r.textContent }; })()`);
    };
    const badPaste = await paste('layout', '{"slots":[{"id":"dock-now","tab":"Bad Tab"}]}');
    if (badPaste.ok !== 'false' || !badPaste.text.startsWith('/slots/0/tab') || /\n\s+at /.test(badPaste.text)) return fail(`bad paste did not name its path: ${JSON.stringify(badPaste)}`);
    const cutPaste = await paste('layout', '{"slots":[{"id":"dock-now"');
    if (cutPaste.ok !== 'false' || !cutPaste.text.startsWith('line 1, column ')) return fail(`cut-off paste did not name its position: ${JSON.stringify(cutPaste)}`);
    const goodPaste = await paste('layout', '{"slots":[{"id":"dock-approvals","order":-1,"title":"Queue"},{"id":"dock-system","hidden":true}]}');
    if (goodPaste.ok !== 'true') return fail(`valid paste rejected: ${JSON.stringify(goodPaste)}`);
    await cdp.eval(`document.querySelector('[data-ui-apply="layout"]').click()`);
    await sleep(300);
    const pastedDock = await dockNow();
    if (pastedDock !== 'approvals:Queue,now:Now') return fail(`pasted ui.json did not reshape the dock: ${pastedDock}`);
    if (await chipNow()) return fail('a valid pasted layout left the ui-config chip up');
    const settingsShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    const settingsPath = process.env.SHOT.replace('cockpit', 'settings');
    fs.writeFileSync(settingsPath, Buffer.from(settingsShot.data, 'base64'));
    const settingsBytes = fs.statSync(settingsPath).size;
    if (settingsBytes < 50000) return fail(`settings screenshot is ${settingsBytes} bytes — a blank render (${settingsPath})`);
    await cdp.eval(`document.querySelector('[data-ui-reset="layout"]').click()`);
    await sleep(300);
    const resetDock = await dockNow();
    if (resetDock !== custom.dock) return fail(`reset did not restore the dock the file gave: ${resetDock} vs ${custom.dock}`);
    if (process.env.UI_MODE === 'corrupt' && (resetDock !== off.dock || !(await chipNow()))) return fail(`reset did not restore the baseline exactly: ${resetDock}, chip ${await chipNow()}`);
    if (await cdp.eval(`window.__ojSameDocument`) !== 1 || await cdp.eval(`location.pathname`) !== '/settings') return fail('the settings page reloaded or navigated while pasting');
    if (await cdp.eval(`document.querySelector('[data-ui-paste="layout"]').value`) !== '') return fail('reset did not clear the paste box');
    const catPaste = await paste('catalog', '{"panel":{"tag":"div","class":"pasted-panel"}}');
    if (catPaste.ok !== 'true') return fail(`valid catalog paste rejected: ${JSON.stringify(catPaste)}`);
    await cdp.eval(`document.querySelector('[data-ui-apply="catalog"]').click()`);
    await sleep(300);
    const catalogText = () => cdp.eval(`document.querySelector('[data-ui-file="catalog"]').textContent`);
    if (!/pasted-panel/.test(await catalogText()) || !/a pasted catalog/.test(await catalogText())) return fail('pasted catalog is not the one shown as held');
    await cdp.eval(`document.querySelector('[data-ui-reset="catalog"]').click()`);
    await sleep(300);
    if (/pasted-panel/.test(await catalogText()) || !/a2ui-stat/.test(await catalogText()) || !/the served file/.test(await catalogText())) return fail('catalog reset did not return to the served file');

    // Authored pages: two extra tabs after the built-in five; the System page renders through the catalog
    // with every binding a dash (no feed); the broken page's card sits in its own tab only, and a real
    // click on the Overview tab and on the System tab still lands their content.
    await cdp.goto(`http://127.0.0.1:${port}/cockpit`);
    const authored = await cdp.eval(`[...document.querySelectorAll('[data-cockpit-tab]')].slice(5).map((e) => e.getAttribute('data-authored-tab') + ':' + e.textContent.trim())`);
    if (authored.join(',') !== 'system:System,broken:Broken') return fail(`authored pages did not become tabs after the built-in five: ${JSON.stringify(authored)}`);
    // Nothing may move forever on a page nobody touches, nor blur what is behind a bar that is always
    // there: each repaints the whole screen every frame (1.7 cores on a phone at rest, 2026-12-29).
    for (const at of ['/', '/cockpit']) {
      await cdp.goto(`http://127.0.0.1:${port}${at}`);
      const restless = await cdp.eval(`(() => { const all = [...document.querySelectorAll('body *')]; return { seen: all.length, moving: document.getAnimations().filter((a) => a.effect?.getComputedTiming().iterations === Infinity).map((a) => a.animationName), blurred: all.filter((e) => getComputedStyle(e).backdropFilter !== 'none' && !e.closest('[role=dialog]')).map((e) => e.tagName + '.' + String(e.className).slice(0, 60)) }; })()`);
      if (restless.seen < 50) return fail(`${at} drew nothing to check for motion: ${JSON.stringify(restless)}`);
      if (restless.moving.length || restless.blurred.length) return fail(`${at} keeps repainting at rest: ${JSON.stringify(restless)}`);
    }
    await cdp.goto(`http://127.0.0.1:${port}/cockpit?tab=page-system`);
    const pageDom = () => cdp.eval(`(() => { const p = document.querySelector('[data-authored-page="system"]'); if (!p) return null; const f = p.querySelector('[data-surface="page-system"]'); return { state: f?.getAttribute('data-state'), title: f?.querySelector('h2')?.textContent, page: !!p.querySelector('.a2ui-page'), stats: p.querySelectorAll('.a2ui-stat').length, dashes: p.querySelectorAll('[data-unresolved]').length, unknown: p.querySelectorAll('.a2ui-unknown').length, text: p.textContent.includes('no feed has seeded') }; })()`);
    const system = await pageDom();
    if (!system || system.state !== 'ok' || system.title !== 'System' || !system.page) return fail(`System page did not render as a tab: ${JSON.stringify(system)}`);
    if (system.stats !== 3 || system.dashes < 4 || system.unknown) return fail(`System page rendered wrong: ${JSON.stringify(system)}`);
    const pageShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    const pagePath = process.env.SHOT.replace('cockpit', 'page');
    fs.writeFileSync(pagePath, Buffer.from(pageShot.data, 'base64'));
    const pageBytes = fs.statSync(pagePath).size;
    if (pageBytes < 50000) return fail(`page screenshot is ${pageBytes} bytes — a blank render (${pagePath})`);
    await cdp.goto(`http://127.0.0.1:${port}/cockpit?tab=page-broken`);
    const broken = await cdp.eval(`(() => { const cards = [...document.querySelectorAll('[data-authored-page]')]; return { cards: cards.map((c) => c.getAttribute('data-authored-page')), text: cards[0]?.textContent.trim() ?? '', frames: document.querySelector('[data-cockpit-tabs]').parentElement.querySelectorAll('[data-surface]').length, headers: document.querySelectorAll('[data-cockpit-tab]').length, ribbon: !!document.querySelector('[data-ribbon]'), body: document.body.textContent.includes('Cockpit') }; })()`);
    if (broken.cards.join() !== 'broken' || !broken.text.includes('Something went wrong') || !broken.text.includes('JSON')) return fail(`broken page raised no error card in its own tab: ${JSON.stringify(broken)}`);
    if (broken.frames !== 0 || broken.headers !== 7 || !broken.ribbon || !broken.body) return fail(`broken page took more than its own tab down: ${JSON.stringify(broken)}`);
    const brokenShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    const brokenPath = process.env.SHOT.replace('cockpit', 'broken');
    fs.writeFileSync(brokenPath, Buffer.from(brokenShot.data, 'base64'));
    const brokenBytes = fs.statSync(brokenPath).size;
    if (brokenBytes < 50000) return fail(`broken-page screenshot is ${brokenBytes} bytes — a blank render (${brokenPath})`);
    const clickTab = async (tab) => {
      const box = await cdp.eval(`(() => { const r = document.querySelector('[data-cockpit-tab="${tab}"]').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
      for (const type of ['mousePressed', 'mouseReleased']) await cdp.send('Input.dispatchMouseEvent', { type, x: box.x, y: box.y, button: 'left', clickCount: 1 });
      await sleep(500);
      return cdp.eval(`location.search`);
    };
    if (await clickTab('overview') !== '?tab=overview') return fail('clicking the Overview tab next to the broken page did not switch tabs');
    const overviewAfter = await cdp.eval(`({ strip: document.querySelectorAll('[data-impairment-strip] [data-source-chip]').length, cards: document.querySelectorAll('[data-authored-page]').length })`);
    if (!overviewAfter.strip || overviewAfter.cards) return fail(`Overview tab not interactive after the broken page: ${JSON.stringify(overviewAfter)}`);
    if (await clickTab('page-system') !== '?tab=page-system') return fail('clicking the System page tab after the broken page did not switch tabs');
    const systemAfter = await pageDom();
    if (!systemAfter || !systemAfter.page || systemAfter.stats !== 3) return fail(`System page not interactive after the broken page: ${JSON.stringify(systemAfter)}`);
    await cdp.goto(`http://127.0.0.1:${port}/cockpit`);

    const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(process.env.SHOT, Buffer.from(shot.data, 'base64'));
    const bytes = fs.statSync(process.env.SHOT).size;
    if (bytes < 50000) return fail(`screenshot is ${bytes} bytes — a blank render (${process.env.SHOT})`);

    // The activity tab: the frame over the agent stream, not ok with no backend, its controls and its sentence in place.
    await cdp.goto(`http://127.0.0.1:${port}/cockpit?tab=activity`);
    const activity = await cdp.eval(`(() => { const f = document.querySelector('[data-surface="agents-ws"]'); return f ? { state: f.getAttribute('data-state'), text: f.textContent.trim(), controls: !!f.querySelector('[data-activity-copy]') && !!f.querySelector('[data-activity-clear]'), filters: f.querySelectorAll('[data-activity-filter]').length } : null; })()`);
    if (!activity || !activity.text) return fail('/cockpit?tab=activity renders no [data-surface="agents-ws"] frame');
    if (activity.state === 'ok') return fail('activity frame claims ok with the backend down');
    if (!activity.controls || activity.filters < 2) return fail(`activity frame is missing its controls (${JSON.stringify(activity)})`);
    if (!activity.text.includes('Nothing yet.')) return fail(`activity frame carries no empty sentence: ${JSON.stringify(activity.text)}`);
    const activityShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    const activityPath = process.env.SHOT.replace('cockpit', 'activity');
    fs.writeFileSync(activityPath, Buffer.from(activityShot.data, 'base64'));
    const activityBytes = fs.statSync(activityPath).size;
    if (activityBytes < 50000) return fail(`activity screenshot is ${activityBytes} bytes — a blank render (${activityPath})`);
    // The chat turn: type, send, and the stubbed ui frame becomes DOM inside the assistant bubble —
    // catalog tags, text as text, no script and no handler, the unknown component a visible placeholder.
    healthUp = true;
    await cdp.goto(`http://127.0.0.1:${port}/`);
    for (let i = 0; i < 50 && await cdp.eval(`!document.querySelector('button[title="Send message"]')`); i++) await sleep(100);
    await cdp.eval(`(() => { const ta = document.querySelector('textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'show me a panel'); ta.dispatchEvent(new Event('input', { bubbles: true })); })()`);
    await sleep(200);
    const sent = await cdp.eval(`(() => { const b = document.querySelector('button[title="Send message"]'); if (!b || b.disabled) return false; b.click(); return true; })()`);
    if (!sent) return fail('the composer never enabled with the stubbed model list');
    // Voice preview: the composer renders and, with no speech backend, no transcript strip mounts above it.
    const composer = await cdp.eval(`({ textarea: !!document.querySelector('textarea'), strip: !!document.querySelector('[data-transcript-preview]') })`);
    if (!composer.textarea) return fail('no composer textarea on /');
    if (composer.strip) return fail('a transcript preview strip mounted with no speech backend');
    let blocks = null;
    for (let i = 0; i < 50 && !blocks; i++) { await sleep(100); blocks = await cdp.eval(`document.querySelector('[data-a2ui-blocks]') ? true : null`); }
    if (!blocks) return fail('no [data-a2ui-blocks] rendered after the stubbed turn');
    const ui = await cdp.eval(`(() => { const b = document.querySelector('[data-a2ui-blocks]'); return {
      heading: b.querySelector('.a2ui-panel > .a2ui-heading')?.textContent,
      text: b.querySelector('.a2ui-text')?.textContent,
      scripts: b.querySelectorAll('script').length, handlers: b.querySelectorAll('[onclick]').length,
      unknown: b.querySelector('[data-unknown-component="widget"]')?.textContent,
      badges: [...b.querySelectorAll('.a2ui-list .a2ui-badge')].map((e) => e.textContent),
      chip: !!b.querySelector('[data-source-chip]'),
      body: !!b.closest('.group')?.querySelector('.prose'),
    }; })()`);
    if (ui.heading !== 'Stubbed panel') return fail(`ui frame heading not rendered: ${JSON.stringify(ui)}`);
    if (ui.text !== '<script>alert(1)</script>' || ui.scripts || ui.handlers) return fail(`ui frame rendered markup, not text: ${JSON.stringify(ui)}`);
    if (!ui.unknown) return fail(`unknown component left no placeholder: ${JSON.stringify(ui)}`);
    if (ui.badges.join(',') !== 'one,two') return fail(`each loop did not bind its items: ${JSON.stringify(ui)}`);
    if (ui.chip) return fail('catalog chip raised although /a2ui-catalog.json is served from dist');
    if (!ui.body) return fail('blocks rendered outside the assistant bubble that carries the text');
    const chatShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    const chatPath = process.env.SHOT.replace('cockpit', 'chat');
    fs.writeFileSync(chatPath, Buffer.from(chatShot.data, 'base64'));
    const chatBytes = fs.statSync(chatPath).size;
    if (chatBytes < 50000) return fail(`chat screenshot is ${chatBytes} bytes — a blank render (${chatPath})`);
    // An answer cut off mid-video, then the app opened again: no tool still reads as running, and Run again
    // pressed before the model list is in keeps the question on screen, then sends it, as a video again.
    const cut = { version: 1, activeId: 'c', conversations: { c: { id: 'c', title: 'a cat on a boat', createdAt: 1, updatedAt: 1, model: 'stub-model', messages: [
      { id: 'q', role: 'user', content: 'a cat on a boat', timestamp: 1 },
      { id: 'a', role: 'assistant', content: '', timestamp: 1, answering: true, toolCalls: [{ id: 't', tool: 'video_generate', arguments: '{}', status: 'running' }] },
    ] } } };
    modelsHeld = true;
    lastChat = null;
    await cdp.eval(`localStorage.setItem('openjarvis-conversations', ${JSON.stringify(JSON.stringify(cut))})`);
    await cdp.goto(`http://127.0.0.1:${port}/`);
    if (await cdp.eval(`!!document.querySelector('.group .animate-spin')`)) return fail('a tool call of a cut-off answer still spins after a relaunch');
    const again = await cdp.eval(`(() => { const b = [...document.querySelectorAll('button')].find((e) => e.textContent.trim() === 'Run again'); b?.click(); return !!b; })()`);
    if (!again) return fail('a cut-off answer offers no Run again');
    await sleep(500);
    const kept = await cdp.eval(`JSON.parse(localStorage.getItem('openjarvis-conversations')).conversations.c.messages.map((m) => m.content)`);
    if (kept[0] !== 'a cat on a boat') return fail(`Run again before the model list lost the question: ${JSON.stringify(kept)}`);
    modelsHeld = false;
    for (let i = 0; i < 50 && !(await cdp.eval(`document.querySelector('.prose')?.textContent.includes('Here is the panel.')`)); i++) await sleep(100);
    const rerun = await cdp.eval(`JSON.parse(localStorage.getItem('openjarvis-conversations')).conversations.c.messages.map((m) => m.role + ':' + m.content)`);
    if (rerun.join('|') !== 'user:a cat on a boat|assistant:Here is the panel.') return fail(`Run again did not send the question once the models came: ${JSON.stringify(rerun)}`);
    const took = await cdp.eval(`document.body.textContent.match(/296[\\d.]*m?s/)?.[0]`);
    if (took !== '296.1s') return fail(`a tool that took 296.1 seconds reads as ${took}`);
    if (lastChat?.use_tool !== 'video_generate') return fail(`Run again of a video asked for ${lastChat?.use_tool ?? 'plain text'}`);
    console.log(`OK: check.sh [${process.env.UI_MODE}] — ui.json ${layout}; shell rendered, ribbon ${JSON.stringify(ribbon)}, dock ${JSON.stringify(dockBodies)}, notifications ${badge} unread (none before the backend answers), avatar ${orbs.join('/')} click -> ${afterClick}, /dashboard -> ${landed}, tabs ${tabs.join('/')} + authored ${authored.join('/')} (System ${system.stats} stats/${system.dashes} dashes, ${pageBytes} bytes; broken -> card in its tab only, ${brokenBytes} bytes, Overview and System clicks land), settings: bad paste ${JSON.stringify(badPaste.text.split(' — ')[0])}, paste -> dock ${pastedDock}, reset -> ${resetDock}${process.env.UI_MODE === 'corrupt' ? ' (= baseline)' : ''}, catalog paste/reset round trip, no reload (${settingsBytes} bytes); active frame ${frame}, activity ${activity.state} (${activityBytes} bytes), ui frame -> heading ${JSON.stringify(ui.heading)} badges ${ui.badges.join('/')} unknown placeholder, no script/handler, composer up with no transcript strip (${chatBytes} bytes), screenshot ${bytes} bytes at ${process.env.SHOT}`);
  } finally {
    modelsHeld = false;
    // asked to close, it takes its helper processes along; killed, they go on writing in the profile
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill();
    await Promise.race([gone, sleep(5000)]);
    chrome.kill('SIGKILL');
    srv.close();
    fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
})().catch((e) => { console.log(`FAIL: ${e.message}`); process.exitCode = 1; });
JS
done
