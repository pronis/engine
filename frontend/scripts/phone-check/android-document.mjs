// The installed Android app asks for a document and presses each Save with the real
// Downloads bridge. Every request to the door baked into the APK is answered by the fake
// door on this machine (DevTools Fetch interception), so no real door or login is touched.
// Usage: node android-document.mjs <devtools port> <door origin> <fake door url> <outdir>
import { writeFileSync } from 'node:fs';

const [,, port, door, fake, dir] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
const forwarded = [];
ws.addEventListener('message', async (e) => {
  const m = JSON.parse(e.data);
  if (m.id) return pending.get(m.id)?.(m);
  if (m.method !== 'Fetch.requestPaused') return;
  const { requestId, request } = m.params;
  const url = fake + request.url.slice(door.length);
  forwarded.push(`${request.method} ${new URL(url).pathname}${new URL(url).search}`);
  try {
    const res = await fetch(url, { method: request.method, headers: request.headers, body: request.postData });
    const body = Buffer.from(await res.arrayBuffer()).toString('base64');
    send('Fetch.fulfillRequest', { requestId, responseCode: res.status, body,
      responseHeaders: [...res.headers].map(([name, value]) => ({ name, value })) });
  } catch { send('Fetch.failRequest', { requestId, errorReason: 'ConnectionRefused' }); }
});
const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
const shot = async (name) => writeFileSync(`${dir}/${name}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
await send('Fetch.enable', { patterns: [{ urlPattern: `${door}/*` }] });
await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
  { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))`);
await send('Page.reload');
await sleep(8000);
// A chat kept from an earlier run shows its card first: act on the newest card only.
const before = await ev(`document.querySelectorAll('[data-save-document]').length`);
const mine = `[...document.querySelectorAll('[data-save-document]')].slice(-3)`;
await ev(`(async () => {
  const ta = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'Écris-moi un document : une lettre de remerciement');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  document.querySelector('button[title="Send message"]')?.click();
})()`);
for (let i = 0; i < 40 && (await ev(`document.querySelectorAll('[data-save-document]').length`)) <= before; i++) await sleep(500);
console.log('bridge', await ev(`typeof window.HaiFiles?.save`));
console.log('buttons', await ev(`JSON.stringify(${mine}.map((b) => b.textContent))`));
await shot('android-document');
for (const f of ['docx', 'pdf', 'md']) { await ev(`${mine}.find((b) => b.dataset.saveDocument === '${f}').click()`); await sleep(1500); }
for (let i = 0; i < 20 && (await ev(`${mine}.some((b) => b.textContent.startsWith('Save as'))`)); i++) await sleep(500);
console.log('labels', await ev(`JSON.stringify(${mine}.map((b) => b.textContent))`));
await shot('android-document-saved');
console.log('door requests', JSON.stringify(forwarded));
ws.close();
