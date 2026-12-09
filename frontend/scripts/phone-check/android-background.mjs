// The installed owner APK asks in Talk, goes to the background, loses its socket while the answer
// is written, and comes back: what the page shows from then on. Against faketalk.py with a slow
// reply (its third argument); the door is faked as in android-talk.mjs. Run `adb reverse
// tcp:<port> tcp:<port>` first. BG_WAIT_S: seconds in the background after the drop (default 20;
// past ~300 Chromium has frozen the hidden page). NO_DROP=1 keeps the socket: only the freeze.
// CUT=stall leaves the socket open but silent both ways instead of cutting it (faketalk.py /stall).
// Usage: node android-background.mjs <devtools port> <door origin> <fake port> <outdir> <package>
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const [,, port, door, fakePort, dir, pkg] = process.argv;
const fake = `http://127.0.0.1:${fakePort}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const adb = (...a) => execFileSync('adb', a).toString();
const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
ws.addEventListener('message', async (e) => {
  const m = JSON.parse(e.data);
  if (m.id) return pending.get(m.id)?.(m);
  if (m.method !== 'Fetch.requestPaused') return;
  const { requestId, request } = m.params;
  try {
    const res = await fetch(fake + request.url.slice(door.length), { method: request.method, headers: request.headers, body: request.postData });
    send('Fetch.fulfillRequest', { requestId, responseCode: res.status, body: Buffer.from(await res.arrayBuffer()).toString('base64'),
      responseHeaders: [...res.headers].map(([name, value]) => ({ name, value })) });
  } catch { send('Fetch.failRequest', { requestId, errorReason: 'ConnectionRefused' }); }
});
const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
const shot = async (name) => writeFileSync(`${dir}/${name}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
await send('Page.enable');
await send('Page.setBypassCSP', { enabled: true });
await send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => {
  const Real = window.WebSocket;
  window.WebSocket = function (url, protocols) {
    return new Real(String(url).replace(${JSON.stringify(door.replace(/^http/, 'ws'))}, 'ws://127.0.0.1:${fakePort}'), protocols);
  };
  Object.assign(window.WebSocket, Real);
  window.WebSocket.prototype = Real.prototype;
  // Every status and error line the page draws, with when: read after the page comes back.
  window.__seen = [];
  const note = () => {
    const s = document.querySelector('[data-talk-status]')?.textContent || '';
    const e = document.querySelector('[data-talk] [role="alert"]')?.textContent || '';
    const last = window.__seen[window.__seen.length - 1];
    if (!last || last.s !== s || last.e !== e) window.__seen.push({ t: Date.now(), s, e, v: document.visibilityState });
  };
  new MutationObserver(note).observe(document, { subtree: true, childList: true, characterData: true });
})()` });
await send('Fetch.enable', { patterns: [{ urlPattern: `${door}/*` }] });
await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
  { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))`);
await send('Page.reload');
await sleep(8000);
if (await ev(`location.pathname`) !== '/talk') {
  await ev(`document.querySelector('button[aria-label="Menu"]')?.click()`);
  await sleep(800);
  await ev(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Talk').click()`);
}
const thread = `document.querySelector('[data-talk-thread]')`;
for (let i = 0; i < 40 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(500);
console.log('status before', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
await ev(`(async () => {
  const ta = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'What time is it?');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  document.querySelector('button[aria-label="Send"]').click();
})()`);
await sleep(500);
const left = Date.now();
adb('shell', 'input', 'keyevent', 'KEYCODE_HOME');
for (let i = 0; i < 40 && (await ev(`document.visibilityState`)) !== 'hidden'; i++) await sleep(250);
console.log('visibility', await ev(`document.visibilityState`));
if (!process.env.NO_DROP) await fetch(`${fake}/${process.env.CUT || 'drop'}`);
// No DevTools call while away: Android may freeze the page, as it does with nobody watching.
await sleep(Number(process.env.BG_WAIT_S || 20) * 1000);
adb('shell', 'am', 'start', '-n', `${pkg}/.MainActivity`); // never monkey: it turns the phone's auto-rotate on
const back = Date.now();
for (let i = 0; i < 60 && !(await ev(`${thread}?.textContent.includes('heard you')`)); i++) await sleep(250);
await sleep(3000);
console.log('answer shown', await ev(`${thread}?.textContent.includes('heard you')`), 'after', Date.now() - back, 'ms back');
console.log('status now', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
console.log('error line now', JSON.stringify(await ev(`document.querySelector('[data-talk] [role="alert"]')?.textContent ?? null`)));
const seen = await ev(`JSON.stringify(window.__seen)`);
for (const s of JSON.parse(seen)) if (s.t >= left) console.log(`  +${s.t - left} ms`, s.v, JSON.stringify(s.s), JSON.stringify(s.e));
await shot('android-background');
ws.close();
