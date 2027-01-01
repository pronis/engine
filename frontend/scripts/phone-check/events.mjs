// The owner build's Events and news page against faketalk.py: the menu entry, the suggestion cards
// and the news, Accept pressed twice quickly (one answer frame must leave), the card moving to
// "Coming up", feedback saved on a card and with a refusal, a star and each range of the news, the
// keyboard order, and any element wider than the screen or smaller than a finger.
// Usage: node events.mjs <chrome> <url> <outdir> <chatlog> [width] [label]   (url is the app root, e.g. http://127.0.0.1:5191/)
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, chatlog, w = '412', label = 'events'] = process.argv;
const width = Number(w);
const port = 9341;
const profile = mkdtempSync(join(tmpdir(), 'events-check-'));
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
const cleanup = () => { proc.kill('SIGKILL'); rmSync(profile, { recursive: true, force: true }); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// A hung CDP call or an outer timeout's SIGTERM skips `finally`, leaving Chrome orphaned with its inotify instances.
process.on('exit', cleanup);
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => process.exit(130));
setTimeout(() => { console.error('events check timed out'); process.exit(2); }, 180_000).unref();
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) { await sleep(200); try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch {} }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); pending.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const shot = async (name, full = false) => {
    const clip = full ? { x: 0, y: 0, width, height: await ev(`Math.max(915, document.querySelector('[data-prospects] .overflow-y-auto')?.scrollHeight + 60 || 0)`), scale: 1 } : undefined;
    if (clip) await send('Emulation.setDeviceMetricsOverride', { width, height: clip.height, deviceScaleFactor: 2, mobile: true });
    writeFileSync(`${dir}/${name}-${width}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
    if (clip) await send('Emulation.setDeviceMetricsOverride', { width, height: 915, deviceScaleFactor: 2, mobile: true });
  };
  await send('Emulation.setDeviceMetricsOverride', { width, height: 915, deviceScaleFactor: 2, mobile: true });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
  await send('Page.navigate', { url });
  await sleep(3000);
  // The first-run sharing question covers every page; answer it "no", dark theme, and load again.
  await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
    { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off', theme: 'dark' }))`);
  await send('Page.navigate', { url });
  // A dev server's first load bundles its dependencies: wait for the app, not a fixed time.
  for (let i = 0; i < 120 && !(await ev(`!!document.querySelector('button[aria-label="Menu"]')`)); i++) await sleep(250);
  await sleep(1500);
  await ev(`document.querySelector('button[aria-label="Menu"]')?.click()`);
  await sleep(800);
  const navButtons = `[...document.querySelectorAll('aside button, nav button')]`;
  console.log('menu', await ev(`JSON.stringify(${navButtons}.map((b) => b.textContent.trim()).filter(Boolean).slice(0, 12))`));
  await shot(`${label}-menu`);
  const entry = await ev(`${navButtons}.some((b) => b.textContent.trim() === 'Events and news')`);
  console.log('menu entry', entry);
  if (!entry) { cleanup(); process.exit(0); } // process.exit skips finally; the build before this change has only the menu, which is the whole "before"
  await ev(`${navButtons}.find((b) => b.textContent.trim() === 'Events and news').click()`);
  // Up to 20 s: an unanswered read gives up after 15 (prospects.ts ANSWER_WAIT_MS).
  for (let i = 0; i < 80 && !(await ev(`!!document.querySelector('[data-prospects]') && !document.querySelector('[data-prospects] [aria-busy="true"]')`)); i++) await sleep(250);
  await sleep(400);
  console.log('path', await ev('location.pathname'));
  console.log('cards', await ev(`JSON.stringify([...document.querySelectorAll('[data-suggestion]')].map((c) => c.dataset.suggestion))`));
  console.log('coming up', await ev(`JSON.stringify([...document.querySelectorAll('[data-accepted]')].map((c) => c.dataset.accepted))`));
  console.log('news', await ev(`JSON.stringify([...document.querySelectorAll('#prospects-news li a')].map((a) => [a.textContent, a.target, a.rel]))`));
  console.log('status line', await ev(`document.querySelector('[data-prospects] [role="status"]')?.textContent ?? ''`));
  console.log('wider than the screen', await ev(`JSON.stringify([...document.querySelectorAll('[data-prospects] *')].filter((e) => e.getBoundingClientRect().right > ${width} + 0.5).map((e) => e.tagName + '.' + e.className).slice(0, 5))`));
  await shot(label, true);
  // Keyboard: Tab order from Refresh through the first card's link and both answers.
  await ev(`document.querySelector('button[aria-label="Refresh"]').focus()`);
  const order = [];
  for (let i = 0; i < 4; i++) {
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
    order.push(await ev(`document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim().slice(0, 30)`));
  }
  console.log('tab order', JSON.stringify(order));
  console.log('focus ring', await ev(`getComputedStyle(document.activeElement).outlineStyle + ' ' + getComputedStyle(document.activeElement).outlineWidth`));
  if (!(await ev(`document.querySelectorAll('[data-suggestion]').length`))) { cleanup(); process.exit(0); } // process.exit skips finally
  // Accept the first card, pressed twice at once: one answer frame, the buttons held meanwhile.
  const first = await ev(`document.querySelector('[data-suggestion]').dataset.suggestion`);
  await ev(`(() => { const b = document.querySelector('[data-suggestion="${first}"] button[aria-label^="Accept"]'); b.click(); b.click(); })()`);
  await sleep(150);
  console.log('held while saving', await ev(`[...document.querySelectorAll('[data-suggestion] :is(button[aria-label^="Accept"], button[aria-label^="Refuse"], button[aria-label^="Saving"])')].every((b) => b.disabled)`));
  await shot(`${label}-saving`);
  for (let i = 0; i < 40 && (await ev(`!!document.querySelector('[data-suggestion="${first}"]')`)); i++) await sleep(250);
  console.log('answer frames the socket got', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"prospects.answer"')).join('\n'));
  console.log('cards after', await ev(`JSON.stringify([...document.querySelectorAll('[data-suggestion]')].map((c) => c.dataset.suggestion))`));
  console.log('coming up after', await ev(`JSON.stringify([...document.querySelectorAll('[data-accepted]')].map((c) => c.dataset.accepted))`));
  await shot(`${label}-accepted`, true);
  const settle = async (gone) => { for (let i = 0; i < 80 && (await ev(gone)); i++) await sleep(250); await sleep(200); };
  const wide = () => ev(`JSON.stringify([...document.querySelectorAll('[data-prospects] *')].filter((e) => e.getBoundingClientRect().right > ${width} + 0.5).map((e) => e.tagName + '.' + e.className).slice(0, 5))`);
  const small = () => ev(`JSON.stringify([...document.querySelectorAll('[data-prospects] button')].filter((b) => b.offsetParent && (b.offsetWidth < 44 || b.offsetHeight < 44)).map((b) => b.getAttribute('aria-label') || b.textContent))`);
  const frames = (kind) => readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes(`"${kind}"`)).join('\n');
  const second = await ev(`document.querySelector('[data-suggestion]')?.dataset.suggestion`);
  if (second) {
    const card = `document.querySelector('[data-suggestion="${second}"]')`;
    const type = async (text) => { await ev(`${card}.querySelector('textarea').focus()`); await send('Input.insertText', { text }); await sleep(100); };
    await ev(`${card}.querySelector('button[aria-label^="Feedback"]').click()`);
    await sleep(200);
    await ev(`[...${card}.querySelectorAll('button')].find((b) => b.textContent === 'More like this').click()`);
    await type('Small rooms, close to home.');
    console.log('feedback form wider than the screen', await wide(), 'smaller than 44px', await small());
    await shot(`${label}-feedback`, true);
    await ev(`${card}.querySelector('button[type="submit"]').click()`);
    await settle(`!!${card}?.querySelector('textarea') && !${card}?.querySelector('[role="alert"]')`);
    console.log('after saving', await ev(`${card}.textContent`));
    console.log('focus after saving', await ev('document.activeElement.getAttribute("aria-label")'));
    await shot(`${label}-feedback-saved`, true);
    // A reason typed, then Refuse pressed instead of Save: it goes along.
    if (!(await ev(`!!${card}.querySelector('textarea')`))) await ev(`${card}.querySelector('button[aria-label^="Feedback"]').click()`);
    await sleep(200);
    await type(' Not on a Friday.');
    await ev(`${card}.querySelector('button[aria-label^="Refuse"]').click()`);
    await settle(`!!${card}`);
    console.log('feedback frames', frames('prospects.answer'));
  }
  await ev(`document.querySelector('#prospects-tab-news').click()`);
  await sleep(300);
  const titles = () => ev(`JSON.stringify([...document.querySelectorAll('#prospects-news li')].map((l) => l.querySelector('a').textContent.slice(0, 40) + (l.querySelector('button[aria-pressed="true"]') ? ' (starred)' : '')))`);
  const range = async (name) => {
    await ev(`[...document.querySelectorAll('#prospects-news [role="group"] button')].find((b) => b.textContent === '${name}').click()`);
    await sleep(600);
    console.log(name, await titles(), await ev(`[...document.querySelectorAll('#prospects-news > p')].map((p) => p.textContent).join(' / ')`));
  };
  await range('Week');
  await ev(`document.querySelector('#prospects-news button[aria-label^="Star"]')?.click()`);
  await sleep(600);
  console.log('starred', await titles(), frames('prospects.star'));
  console.log('news wider than the screen', await wide(), 'smaller than 44px', await small());
  await shot(`${label}-week`, true);
  await range('Month');
  await range('Starred');
  await shot(`${label}-starred`, true);
  await range('Latest');
  await shot(`${label}-latest`, true);
  ws.close();
} finally {
  // Chrome's children still write to the profile for a moment after the kill.
  proc.kill('SIGKILL');
  await sleep(500);
  cleanup();
}
