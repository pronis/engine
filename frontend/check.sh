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
const SSE_TURN = [
  `event: ui\ndata: ${JSON.stringify(UI_FRAME)}\n`,
  `data: ${JSON.stringify({ choices: [{ delta: { content: 'Here is the panel.' } }] })}\n`,
  `data: ${JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] })}\n`,
  'data: [DONE]\n',
].join('\n') + '\n';

// Static server with SPA fallback: /cockpit must land on index.html.
// Anything under /v1 or /health answers 503 so the app sees a dead backend, not the SPA shell —
// except the two routes the stubbed turn needs; /health stays 503 so every source still reads offline.
function serve(dist, port) {
  return new Promise((res) => {
    const srv = http.createServer((req, resp) => {
      const url = new URL(req.url, 'http://x');
      if (req.method === 'GET' && url.pathname === '/v1/models') { resp.writeHead(200, { 'content-type': 'application/json' }); resp.end(JSON.stringify({ object: 'list', data: [{ id: 'stub-model', object: 'model', created: 0, owned_by: 'check' }] })); return; }
      if (req.method === 'POST' && url.pathname === '/v1/chat/completions') { resp.writeHead(200, { 'content-type': 'text/event-stream' }); resp.end(SSE_TURN); return; }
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
  const chrome = spawn(process.env.CHROME, [
    '--headless=old', '--no-sandbox', '--disable-crash-reporter', '--ozone-platform=headless',
    '--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--in-process-gpu', '--hide-scrollbars',
    '--window-size=1280,900', `--user-data-dir=${profile}`, `--remote-debugging-port=${cdpPort}`, 'about:blank',
  ], { stdio: 'ignore' });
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
    // Notifications: the app's own api-offline entry is in the feed, unread, and the ribbon badge counts it.
    await cdp.eval(`document.querySelector('[data-dock-tab="now"]').click()`);
    await sleep(300);
    const feed = await cdp.eval(`(() => { const n = document.querySelector('[data-dock-body] [data-notifications] [data-notification^="source:api:offline:"]'); return n ? { read: n.getAttribute('data-read'), text: n.textContent.trim() } : null; })()`);
    if (!feed) return fail('no api-offline notification in the dock Now feed with the backend down');
    const badge = await cdp.eval(`document.querySelector('[data-ribbon] [data-notifications-unread]')?.textContent.trim() || ''`);
    if (!badge || badge === '0') return fail(`ribbon carries no unread notifications badge (got ${JSON.stringify(badge)})`);
    const unreadFeed = await cdp.eval(`document.querySelector('[data-notifications]')?.getAttribute('data-unread')`);
    if (unreadFeed !== badge) return fail(`ribbon badge ${badge} does not match the feed's unread count ${unreadFeed}`);
    const approvalsChip = await cdp.eval(`!!document.querySelector('[data-source-chip="approvals"]')`);
    if (!approvalsChip) return fail('ribbon carries no approvals chip with the backend down');
    // The avatar: both orbs in the DOM, grey offline with no backend, and a real click on the ribbon one opens the cockpit.
    const orbs = await cdp.eval(`[...document.querySelectorAll('[data-avatar-ring]')].map((e) => e.getAttribute('data-avatar-state'))`);
    if (orbs.length !== 2) return fail(`expected 2 avatar orbs (ribbon + dock), got ${JSON.stringify(orbs)}`);
    if (!orbs.every((s) => s === 'offline')) return fail(`avatar not offline with the backend down: ${JSON.stringify(orbs)}`);
    const dockShot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(process.env.SHOT.replace('cockpit', 'dock'), Buffer.from(dockShot.data, 'base64'));

    const orbBox = await cdp.eval(`(() => { const r = document.querySelector('[data-ribbon] [data-avatar-state="offline"]').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
    for (const type of ['mousePressed', 'mouseReleased']) await cdp.send('Input.dispatchMouseEvent', { type, x: orbBox.x, y: orbBox.y, button: 'left', clickCount: 1 });
    await sleep(500);
    const afterClick = await cdp.eval(`location.pathname`);
    if (afterClick !== '/cockpit') return fail(`clicking the avatar landed on ${afterClick}, expected /cockpit`);

    await cdp.goto(`http://127.0.0.1:${port}/dashboard`);
    const landed = await cdp.eval(`location.pathname + location.search`);
    if (landed !== '/cockpit?tab=overview') return fail(`/dashboard landed on ${landed}, expected /cockpit?tab=overview`);
    const strip = await cdp.eval(`document.querySelectorAll('[data-impairment-strip] [data-source-chip]').length`);
    if (!strip) return fail('overview tab has no impairment strip chips');

    await cdp.goto(`http://127.0.0.1:${port}/cockpit`);
    const tabs = await cdp.eval(`[...document.querySelectorAll('[data-cockpit-tab]')].map((e) => e.textContent.trim())`);
    if (tabs.length !== 5) return fail(`expected 5 cockpit tab headers, got ${JSON.stringify(tabs)}`);
    const frame = await cdp.eval(`document.querySelector('[data-surface]')?.getAttribute('data-state')`);
    if (!frame) return fail('no [data-surface] frame on /cockpit');
    // The layout file: the layout-bearing DOM under ui.json versus under ?ui=off.
    const layoutDom = () => cdp.eval(`({ cockpit: document.querySelector('[data-cockpit-tabs]').outerHTML, dock: [...document.querySelectorAll('[data-dock-tab]')].map((e) => e.getAttribute('data-dock-tab') + ':' + e.textContent.trim()).join(','), chip: document.querySelector('[data-source-chip="ui-config"]')?.getAttribute('title') ?? document.querySelector('[data-source-chip="ui-config"] [title]')?.getAttribute('title') ?? null })`);
    const custom = await layoutDom();
    await cdp.goto(`http://127.0.0.1:${port}/cockpit?ui=off`);
    const off = await layoutDom();
    const offTabs = await cdp.eval(`[...document.querySelectorAll('[data-cockpit-tab]')].map((e) => e.getAttribute('data-cockpit-tab'))`);
    if (offTabs.join('/') !== 'overview/activity/approvals/senses/replay') return fail(`?ui=off did not render the baseline tabs: ${offTabs.join('/')}`);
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
    console.log(`OK: check.sh [${process.env.UI_MODE}] — ui.json ${layout}; shell rendered, ribbon ${JSON.stringify(ribbon)}, dock ${JSON.stringify(dockBodies)}, notifications ${badge} unread incl. ${JSON.stringify(feed.text)}, avatar ${orbs.join('/')} click -> ${afterClick}, /dashboard -> ${landed}, tabs ${tabs.join('/')}, active frame ${frame}, activity ${activity.state} (${activityBytes} bytes), ui frame -> heading ${JSON.stringify(ui.heading)} badges ${ui.badges.join('/')} unknown placeholder, no script/handler, composer up with no transcript strip (${chatBytes} bytes), screenshot ${bytes} bytes at ${process.env.SHOT}`);
  } finally {
    chrome.kill('SIGKILL');
    srv.close();
    fs.rmSync(profile, { recursive: true, force: true });
  }
})().catch((e) => { console.log(`FAIL: ${e.message}`); process.exitCode = 1; });
JS
done
