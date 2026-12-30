// The owner build's Talk page against faketalk.py: the snapshot's messages, a chat typed and sent
// with Enter, the streamed reply, the drawer's talk list, and any element wider than the screen.
// Usage: node talk.mjs <chrome> <url> <outdir> <chatlog> [width]   (url is the page, e.g. http://127.0.0.1:5191/talk)
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, chatlog, w = '412'] = process.argv;
const width = Number(w);
const port = 9339;
const profile = mkdtempSync(join(tmpdir(), 'talk-check-'));
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) { await sleep(200); try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch {} }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); pending.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const shot = async (name) => writeFileSync(`${dir}/${name}-${width}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
  await send('Emulation.setDeviceMetricsOverride', { width, height: 915, deviceScaleFactor: 1, mobile: width < 600 });
  await send('Page.navigate', { url });
  await sleep(3000);
  // The first-run sharing question covers every page; answer it "no" and load again.
  await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
    { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))`);
  await send('Page.navigate', { url });
  const thread = `document.querySelector('[data-talk-thread]')`;
  for (let i = 0; i < 40 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(500);
  console.log('status', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
  console.log('messages at start', await ev(`${thread}?.children.length`));
  await shot('talk-approval');
  console.log('approval card', await ev(`document.querySelector('[data-talk-approval="a1"]')?.textContent`));
  await ev(`document.querySelector('[data-talk-approval="a1"] button[aria-label="Approve"]').click()`);
  for (let i = 0; i < 20 && (await ev(`!!document.querySelector('[data-talk-approval]')`)); i++) await sleep(250);
  console.log('approval frames the socket got', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"approval"')).join('\n'));
  console.log('cards left', await ev(`document.querySelectorAll('[data-talk-approval]').length`));
  // Type and press Enter, the way a thumb keyboard sends.
  await ev(`(async () => {
    const ta = document.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'What time is it?');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  })()`);
  for (let i = 0; i < 40 && !(await ev(`${thread}?.textContent.includes('heard you')`)); i++) await sleep(250);
  await sleep(500);
  console.log('messages after chat', await ev(`${thread}?.children.length`));
  console.log('reply text length', await ev(`${thread}.children[${thread}.children.length - 1].textContent.length`));
  console.log('reply text', await ev(`${thread}.children[${thread}.children.length - 1].textContent`));
  console.log('frame the socket got', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"chat"')).join('\n'));
  await shot('talk');
  await ev(`document.querySelector('button[aria-label="Talks"]').click()`);
  await sleep(300);
  console.log('drawer talks', await ev(`JSON.stringify([...document.querySelectorAll('[data-talk-drawer] button')].map((b) => b.textContent))`));
  await shot('talk-drawer');
  console.log('wider than screen', await ev(`JSON.stringify([...document.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).map((e) => e.tagName + '.' + String(e.className).slice(0, 40)))`));
  ws.close();
} finally { proc.kill(); }
