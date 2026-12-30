// The owner build's Talk page on a talk an @jarvis turn is writing, against `JARVIS=1.2 faketalk.py <port> <log>`:
// the drawer marks it answering, opened it shows each tool call as it is made with the Stop button
// and the pending reply, Stop sends {type:'chat.stop',talk}, and Send is back once the row stops answering.
// Usage: node talk-jarvis.mjs <chrome> <url> <outdir> <chatlog> [width]
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, chatlog, w = '412'] = process.argv;
const width = Number(w);
const port = 9341;
const profile = mkdtempSync(join(tmpdir(), 'talk-jarvis-'));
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
  await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
    { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))`);
  await send('Page.navigate', { url });
  const thread = `document.querySelector('[data-talk-thread]')`;
  for (let i = 0; i < 40 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(500);
  const button = () => ev(`document.querySelector('form button[type=submit]')?.getAttribute('aria-label')`);
  const tools = () => ev(`${thread}.querySelectorAll('[data-testid="tool-call"], [class*="tool"]').length`);
  console.log('button before opening', await button());
  await ev(`document.querySelector('button[aria-label="Talks"]').click()`);
  await sleep(500);
  const rows = () => ev(`JSON.stringify([...document.querySelectorAll('[data-talk-drawer] [data-talk-row]')].map((b) => b.textContent))`);
  for (let i = 0; i < 40 && !(await ev(`document.querySelector('[data-talk-answering]') !== null`)); i++) await sleep(250);
  console.log('drawer rows', await rows());
  await shot('talk-jarvis-drawer');
  await ev(`[...document.querySelectorAll('[data-talk-drawer] [data-talk-row]')].find((b) => b.textContent.includes('Lunch'))?.click()`);
  const seen = [];
  for (let i = 0; i < 8; i++) {
    await sleep(1250);
    seen.push(await ev(`(${thread}.textContent.match(/web_search/g) || []).length`));
  }
  console.log('web_search mentions on screen every 1.25 s (rise as steps arrive)', JSON.stringify(seen));
  const state = `${await button()} | ${await ev(`[...document.querySelectorAll('p')].map((p) => p.textContent).find((t) => t.includes('answering'))`)}`;
  console.log('button | note while answering', state);
  await shot('talk-jarvis-answering');
  console.log('talk.open frames', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"talk.open"')).length);
  if ((await button()) === 'Stop') {
    await ev(`document.querySelector('form button[type=submit]').click()`);
    await sleep(800);
    console.log('stop frames', JSON.stringify(readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"chat.stop"'))));
  }
  console.log('button after the turn ended', await button());
  await shot('talk-jarvis-ended');
  console.log('wider than screen', await ev(`JSON.stringify([...document.querySelectorAll('body *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).map((e) => e.tagName + '.' + String(e.className).slice(0, 30)).slice(0, 5))`));
} finally {
  proc.kill();
}
