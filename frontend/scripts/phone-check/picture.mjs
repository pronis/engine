// Attach a picture, send it with a question, and screenshot the composer and the sent bubble.
// Usage: node picture.mjs <chrome> <url> <picture> <outdir> [width]   (the fake door logs the chat it got)
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const [,, chrome, url, picture, dir, w = '412'] = process.argv;
const width = Number(w);
const port = 9335;
const profile = mkdtempSync(join(tmpdir(), 'picture-check-'));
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
  await sleep(6000);
  await send('DOM.enable');
  const doc = await send('DOM.getDocument');
  const input = await send('DOM.querySelector', { nodeId: doc.result.root.nodeId, selector: 'input[type=file]' });
  console.log('accept', await ev(`document.querySelector('input[type=file]').accept`));
  await send('DOM.setFileInputFiles', { nodeId: input.result.nodeId, files: [resolve(picture)] });
  for (let i = 0; i < 20 && !(await ev(`!!document.querySelector('[data-attachment-chip=picture]')`)); i++) await sleep(250);
  console.log('chip', await ev(`document.querySelector('[data-attachment-chip=picture]')?.textContent`));
  await shot('composer');
  await ev(`(async () => {
    const ta = document.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'Quel est le total ?');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
    document.querySelector('button[title="Send message"]')?.click();
  })()`);
  for (let i = 0; i < 30 && !(await ev(`document.body.innerText.includes('Got both.')`)); i++) await sleep(500);
  console.log('bubble', await ev(`JSON.stringify([...document.querySelectorAll('img[data-sent-picture]')].map((i) => [i.alt, i.naturalWidth, i.naturalHeight, Math.round(i.getBoundingClientRect().width)]))`));
  await shot('sent');
  // A restart: the picture comes back from IndexedDB, not as its name alone.
  await send('Page.navigate', { url });
  for (let i = 0; i < 30 && !(await ev(`!!document.querySelector('img[data-sent-picture]')`)); i++) await sleep(500);
  console.log('after reload', await ev(`JSON.stringify([...document.querySelectorAll('img[data-sent-picture]')].map((i) => [i.alt, i.naturalWidth, i.naturalHeight]))`));
  await shot('reloaded');
  ws.close();
} finally { proc.kill(); }
