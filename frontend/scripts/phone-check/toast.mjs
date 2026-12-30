// Opens the phone build in a 412x915 headless page, fires one toast through the app's own sonner, screenshots it.
import { spawn } from 'node:child_process';
const [,, chrome, url, out] = process.argv;
const port = 9333;
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', `--remote-debugging-port=${port}`, '--user-data-dir=' + (process.argv[5] ?? '/tmp/phone-check-prof'), '--window-size=412,915', 'about:blank'], { stdio: 'ignore' });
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
  await send('Emulation.setDeviceMetricsOverride', { width: 412, height: 915, deviceScaleFactor: 1, mobile: true });
  await send('Page.navigate', { url });
  await sleep(6000);
  const r = await send('Runtime.evaluate', { awaitPromise: true, returnByValue: true, expression: `(async () => {
    const u = performance.getEntriesByType('resource').map((e) => e.name).find((n) => n.includes('/deps/sonner.js'));
    if (!u) return 'no sonner url';
    (await import(u)).toast.error('The assistant is not reachable right now. Try again in a minute.');
    await new Promise((r) => setTimeout(r, 800));
    const t = document.querySelector('[data-sonner-toast]')?.getBoundingClientRect();
    const bar = document.querySelector('[data-ribbon]')?.getBoundingClientRect();
    return JSON.stringify({ toastTop: t?.top, toastBottom: t?.bottom, barBottom: bar?.bottom, h: innerHeight });
  })()` });
  console.log(r.result?.result?.value ?? JSON.stringify(r));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  (await import('node:fs')).writeFileSync(out, Buffer.from(shot.result.data, 'base64'));
  ws.close();
} finally { proc.kill(); }
