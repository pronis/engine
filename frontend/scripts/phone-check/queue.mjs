// Phone build, door down: queue two messages, reload, then wait for the fake door and the flush.
import { spawn } from 'node:child_process';
import { writeFileSync, existsSync, readFileSync } from 'node:fs';
const [,, chrome, url, dir, phase] = process.argv;
const port = 9334;
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', `--remote-debugging-port=${port}`, `--user-data-dir=${dir}/prof-queue`, 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let target;
for (let i = 0; i < 50 && !target; i++) { await sleep(200); try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch {} }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); pending.get(m.id)?.(m); });
const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
const shot = async (name) => writeFileSync(`${dir}/${name}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
await send('Emulation.setDeviceMetricsOverride', { width: 412, height: 915, deviceScaleFactor: 1, mobile: true });
const state = () => ev(`JSON.stringify({
  note: [...document.querySelectorAll('[role=status]')].map((e) => e.textContent).filter((t) => /offline/.test(t)),
  waiting: [...document.querySelectorAll('*')].filter((e) => e.childElementCount === 0 && e.textContent === 'Waiting to send').length,
  sendDisabled: document.querySelector('button[title="Send message"], button[title^="Pick a model"]')?.disabled,
  sendTitle: document.querySelector('button[title="Send message"], button[title^="Pick a model"]')?.title,
  answer: document.body.innerText.includes('Got both.'),
})`);
const typeAndSend = (text) => ev(`(async () => {
  const ta = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, ${JSON.stringify(text)});
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  document.querySelector('button[title="Send message"]')?.click();
  await new Promise((r) => setTimeout(r, 1500));
})()`);
const dismiss = () => ev(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === "Don't share")?.click()`);
await send('Page.navigate', { url });
await sleep(6000);
await dismiss(); await sleep(500);
if (phase === 'queue') {
  console.log('cold offline', await state());
  await typeAndSend('first'); await typeAndSend('second');
  console.log('after two sends', await state());
  await shot('queued');
  await send('Page.reload'); await sleep(6000); await dismiss(); await sleep(500);
  console.log('after reload', await state());
} else {
  for (let i = 0; i < 45 && !(await ev(`document.body.innerText.includes('Got both.')`)); i++) await sleep(1000);
  console.log('after door up', await state());
  await shot('flushed');
}
ws.close(); proc.kill();
