// The owner build's Talk page during an answer, against faketalk.py: another talk opened from the
// drawer while the reply streams must show (and become live when the reply ends), the reply's text
// before and after its tool call must be two bubbles with the call between them, and a past talk
// must be deletable from the drawer with two taps.
// Usage: node talk-turn.mjs <chrome> <url> <outdir> <chatlog> [width]
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, chatlog, w = '412'] = process.argv;
const width = Number(w);
const port = 9340;
const profile = mkdtempSync(join(tmpdir(), 'talk-turn-'));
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
  const text = `${thread}?.textContent ?? ''`;
  for (let i = 0; i < 40 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(500);
  console.log('status', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
  const chat = (words) => ev(`(async () => {
    const ta = document.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, ${JSON.stringify(words)});
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  })()`);
  const answering = () => ev(`document.querySelector('button[aria-label="Stop"]') !== null`);
  // One whole answer first: text, a tool call, more text.
  await chat('What time is it?');
  for (let i = 0; i < 20 && !(await answering()); i++) await sleep(100);
  for (let i = 0; i < 60 && (await answering()); i++) await sleep(250);
  // Each bubble in order: which hold the first text, the tool card, the rest.
  console.log('reply bubbles (first text, tool, rest)', await ev(`(() => {
    const kids = [...${thread}.children];
    const where = (s) => kids.findIndex((k) => k.textContent.includes(s));
    return JSON.stringify([where('let me look'), where('clock'), where('heard you'), kids.length]);
  })()`));
  await shot('talk-cut');
  await chat('And now?');
  for (let i = 0; i < 40 && !(await answering()); i++) await sleep(100);
  // Mid-answer: open the drawer and read the old talk.
  await ev(`document.querySelector('button[aria-label="Talks"]').click()`);
  await sleep(400);
  console.log('drawer during answer', await ev(`JSON.stringify([...document.querySelectorAll('[data-talk-drawer] [data-talk-row]')].map((b) => b.textContent))`));
  await ev(`[...document.querySelectorAll('[data-talk-drawer] [data-talk-row]')].find((b) => b.textContent.includes('trains'))?.click()`);
  const seen = [];
  for (let i = 0; i < 12; i++) { await sleep(250); seen.push(await ev(`(${text}).includes('platform 4')`)); }
  console.log('old talk shown during answer (every 250 ms)', JSON.stringify(seen));
  await shot('talk-reading');
  for (let i = 0; i < 60 && (await answering()); i++) await sleep(250);
  await sleep(800);
  console.log('after the answer: old talk shown', await ev(`(${text}).includes('platform 4')`), 'reading note', await ev(`document.body.textContent.includes('Reading.')`));
  console.log('talk frames sent', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"talk.open"')).length);
  await ev(`document.querySelector('button[aria-label="Talks"]').click()`);
  await sleep(400);
  await shot('talk-drawer-rows');
  // Delete: the first tap arms, the second sends.
  const del = `document.querySelector('[data-talk-drawer] [data-talk-delete]:not([disabled])')`;
  console.log('delete buttons (enabled)', await ev(`document.querySelectorAll('[data-talk-drawer] [data-talk-delete]:not([disabled])').length`),
    'disabled', await ev(`document.querySelectorAll('[data-talk-drawer] [data-talk-delete][disabled]').length`));
  await ev(`${del}?.click()`);
  await sleep(200);
  console.log('after one tap: delete frames', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"talk.delete"')).length);
  await ev(`document.querySelector('[data-talk-drawer] [data-talk-delete].armed, [data-talk-drawer] [data-talk-delete][data-armed]')?.click()`);
  await sleep(500);
  console.log('after two taps: delete frames', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"talk.delete"')).join('\n'));
  console.log('rows left', await ev(`JSON.stringify([...document.querySelectorAll('[data-talk-drawer] [data-talk-row]')].map((b) => b.textContent))`));
  // The bell counts the main engine's approvals from the Talk socket, and its dock answers them there.
  await ev(`document.querySelector('[data-talk-drawer]') && document.querySelector('button[aria-label="Talks"]').click()`);
  console.log('bell count', await ev(`document.querySelector('[data-approvals-count]')?.textContent`));
  await ev(`document.querySelector('[data-approvals-count]').click()`);
  await sleep(600);
  console.log('dock rows', await ev(`JSON.stringify([...document.querySelectorAll('[data-dock] [data-approval]')].map((r) => r.getAttribute('data-approval') + ': ' + r.textContent.slice(0, 40)))`));
  await shot('talk-dock-approvals');
  await ev(`[...document.querySelectorAll('[data-dock] [data-approval] button')].find((b) => b.textContent.includes('Approve'))?.click()`);
  for (let i = 0; i < 20 && (await ev(`document.querySelectorAll('[data-dock] [data-approval]').length`)); i++) await sleep(250);
  console.log('dock approval frames', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"approval"')).join('\n'));
  console.log('dock rows left', await ev(`document.querySelectorAll('[data-dock] [data-approval]').length`), 'bell', await ev(`document.querySelector('[data-approvals-count]')?.textContent`));
  ws.close();
} finally { proc.kill(); }
