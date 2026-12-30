// Ask for a document, screenshot the card with its preview and three Save buttons, then
// press each with a stand-in for the Android Downloads bridge and print what it got.
// Usage: node document.mjs <chrome> <url> <outdir> [width]   (the fake door answers with document_write)
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, dir, w = '412'] = process.argv;
const width = Number(w);
const port = 9337;
const profile = mkdtempSync(join(tmpdir(), 'document-check-'));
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
  await ev(`(async () => {
    const ta = document.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'Écris-moi un document : une lettre de remerciement');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
    document.querySelector('button[title="Send message"]')?.click();
  })()`);
  for (let i = 0; i < 30 && !(await ev(`!!document.querySelector('[data-save-document]')`)); i++) await sleep(500);
  console.log('card', await ev(`JSON.stringify({
    title: document.querySelector('[data-save-document]')?.closest('.rounded-lg')?.querySelector('.font-medium')?.textContent,
    heading: document.querySelector('.prose h1')?.textContent,
    table: document.querySelectorAll('.prose table td').length,
    buttons: [...document.querySelectorAll('[data-save-document]')].map((b) => b.textContent),
    wide: [...document.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).length,
  })`));
  await shot('document');
  // Each Save, with a stand-in for the Android app's Downloads bridge.
  await ev(`window.HaiFiles = { save: (u, n, m) => ((window.__saved = [...(window.__saved || []), [u.slice(0, u.indexOf(',') + 1), n, m]]), true) }`);
  for (const f of ['docx', 'pdf', 'md']) { await ev(`document.querySelector('[data-save-document="${f}"]').click()`); await sleep(500); }
  console.log('saved', await ev(`JSON.stringify(window.__saved)`));
  console.log('labels', await ev(`JSON.stringify([...document.querySelectorAll('[data-save-document]')].map((b) => b.textContent))`));
  await shot('document-saved');
  ws.close();
} finally { proc.kill(); }
