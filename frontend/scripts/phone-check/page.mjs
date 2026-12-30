// Opens one route of the phone build in a 412x915 headless page and screenshots the whole page.
// Prints every element wider than the viewport (the cause of a sideways scroll) and the size of each range slider.
// Usage: node page.mjs <chrome> <url> <out.png> [width]
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chrome, url, out, w = '412'] = process.argv;
const width = Number(w);
const port = 9334;
const profile = mkdtempSync(join(tmpdir(), 'phone-check-'));
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, `--window-size=${width},915`, 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    await sleep(200);
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch {}
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); pending.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  await send('Emulation.setDeviceMetricsOverride', { width, height: 915, deviceScaleFactor: 1, mobile: true });
  await send('Page.navigate', { url });
  await sleep(3000);
  // The first-run sharing question covers every page; answer it "no" and load again.
  await send('Runtime.evaluate', { expression: `localStorage.setItem('openjarvis-settings', JSON.stringify(
    { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))` });
  await send('Page.navigate', { url });
  await sleep(6000);
  const r = await send('Runtime.evaluate', { returnByValue: true, expression: `(() => {
    const vw = document.documentElement.clientWidth;
    const wide = [...document.querySelectorAll('body *')].filter((e) => e.getBoundingClientRect().right > vw + 1)
      .map((e) => e.tagName + '.' + String(e.className).slice(0, 60) + ' right=' + Math.round(e.getBoundingClientRect().right));
    const sliders = [...document.querySelectorAll('input[type=range]')].map((e) => {
      const b = e.getBoundingClientRect(); return Math.round(b.width) + 'x' + Math.round(b.height);
    });
    const scroller = [...document.querySelectorAll('.overflow-y-auto')].sort((a, b) => b.scrollHeight - a.scrollHeight)[0];
    return JSON.stringify({ vw, scrollW: document.documentElement.scrollWidth, wide: wide.slice(0, 15), sliders,
      pageH: scroller ? scroller.scrollHeight : document.body.scrollHeight });
  })()` });
  const info = JSON.parse(r.result.result.value);
  console.log(JSON.stringify(info, null, 1));
  // Tall enough to hold the whole scrolling settings column in one image.
  await send('Emulation.setDeviceMetricsOverride', { width, height: Math.min(info.pageH + 120, 9000), deviceScaleFactor: 1, mobile: true });
  await sleep(800);
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(out, Buffer.from(shot.result.data, 'base64'));
  ws.close();
} finally { proc.kill(); }
