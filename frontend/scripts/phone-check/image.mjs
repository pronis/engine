// Press the Image chip, ask for a picture, and screenshot the answer with the picture in it;
// then block the engine's image route, load again, and show the device's copy.
// Usage: node image.mjs <chrome> <url> <outdir> [width]   (the fake door logs the chat it got)
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, w = '412'] = process.argv;
const width = Number(w);
const port = 9336;
const profile = mkdtempSync(join(tmpdir(), 'image-check-'));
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
  await ev(`document.querySelector('[data-image-mode]').click()`);
  await sleep(300);
  console.log('chip pressed', await ev(`document.querySelector('[data-image-mode]').getAttribute('aria-pressed')`));
  await ev(`(async () => {
    const ta = document.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'Un chat sur un vélo');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
    document.querySelector('button[title="Send message"]')?.click();
  })()`);
  for (let i = 0; i < 30 && !(await ev(`!!document.querySelector('img[alt="Generated image"]')?.naturalWidth`)); i++) await sleep(500);
  console.log('image', await ev(`JSON.stringify([...document.querySelectorAll('img[alt="Generated image"]')].map((i) => [i.naturalWidth, i.naturalHeight, Math.round(i.getBoundingClientRect().width)]))`));
  // Save picture, with a stand-in for the Android app's gallery bridge.
  await ev(`window.HaiGallery = { save: (u, n) => ((window.__saved = [u.slice(0, 22), n]), true) }`);
  await ev(`document.querySelector('[data-save-picture]').click()`);
  await sleep(300);
  console.log('saved', await ev(`JSON.stringify([window.__saved, document.querySelector('[data-save-picture]').textContent])`));
  await shot('image');
  // The engine out of reach: the picture comes back from the device's copy.
  await send('Network.enable');
  await send('Network.setBlockedURLs', { urls: ['*/v1/images/*'] });
  await send('Page.navigate', { url });
  await sleep(6000);
  console.log('image offline', await ev(`JSON.stringify([...document.querySelectorAll('img[alt="Generated image"]')].map((i) => [i.naturalWidth, i.naturalHeight, i.src.slice(0, 22)]))`));
  await shot('image-offline');
  ws.close();
} finally { proc.kill(); }
