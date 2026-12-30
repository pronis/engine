// The owner build's Talk page in headless Chrome, through what Android does to a backgrounded app:
// ask, hide the page, freeze it (no script runs: the debugger holds it, as Chromium's freeze of a
// hidden page does; DevTools' own freeze state reloads the page on thaw in headless Chrome), cut
// the socket while frozen, let the answer finish, then thaw and show the page again.
// Prints every status and error line the page drew from then on, and whether the answer shows.
// Against faketalk.py <port> <log> 3 (a slow reply). FROZEN_S: seconds frozen (default 150, past
// the link's 120 s silence limit).
// Usage: node talk-background.mjs <chrome> <url of /talk> <fake port> <outdir> [width]
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chromePath, url, fakePort, dir, width = '412'] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cdpPort = 9300 + Math.floor(Math.random() * 500);
const chrome = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chromePath, '--headless', '--no-sandbox', `--remote-debugging-port=${cdpPort}`,
  `--user-data-dir=${mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'talk-bg-'))}`, `--window-size=${width},915`, 'about:blank'], { stdio: 'ignore' });
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    await sleep(200);
    try { target = (await (await fetch(`http://127.0.0.1:${cdpPort}/json`)).json()).find((t) => t.type === 'page'); } catch { /* not up yet */ }
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); if (m.id) pending.get(m.id)?.(m); });
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => {
    // Headless Chrome is never hidden: the page's visibility follows window.__hidden instead.
    Object.defineProperty(Document.prototype, 'hidden', { get: () => !!window.__hidden });
    Object.defineProperty(Document.prototype, 'visibilityState', { get: () => (window.__hidden ? 'hidden' : 'visible') });
    window.__seen = [];
    const note = () => {
      const s = document.querySelector('[data-talk-status]')?.textContent || '';
      const e = document.querySelector('[data-talk] [role="alert"]')?.textContent || '';
      const last = window.__seen[window.__seen.length - 1];
      if (!last || last.s !== s || last.e !== e) window.__seen.push({ t: Date.now(), s, e });
    };
    new MutationObserver(note).observe(document, { subtree: true, childList: true, characterData: true });
  })()` });
  await send('Page.navigate', { url });
  const thread = `document.querySelector('[data-talk-thread]')`;
  // The service worker's first install takes control and reloads the page (autoUpdate): wait it out,
  // or the reload lands on the thaw and a fresh page, not the frozen one, is what gets checked.
  for (let i = 0; i < 80 && !(await ev(`!!navigator.serviceWorker?.controller`)); i++) await sleep(250);
  await sleep(2000);
  for (let i = 0; i < 60 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(250);
  await ev(`window.__loaded = true`); // gone after a reload: says the checked page is the frozen one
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
  const visible = (shown) => ev(`window.__hidden = ${!shown}; document.dispatchEvent(new Event('visibilitychange'))`);
  await visible(false);
  await send('Debugger.enable');
  await send('Debugger.pause');
  await fetch(`http://127.0.0.1:${fakePort}/${process.env.CUT || 'drop'}`);
  await sleep(Number(process.env.FROZEN_S || 150) * 1000);
  await send('Debugger.resume');
  await send('Debugger.disable');
  await sleep(Number(process.env.SHOW_AFTER_MS || 0)); // timers run late before the page shows
  await visible(true);
  const back = Date.now();
  for (let i = 0; i < 60 && !(await ev(`${thread}?.textContent.includes('heard you')`)); i++) await sleep(250);
  await sleep(3000);
  console.log('answer shown', await ev(`${thread}?.textContent.includes('heard you')`), 'within', Date.now() - back, 'ms of coming back');
  console.log('same page (no reload)', await ev(`window.__loaded === true`));
  console.log('status now', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
  console.log('error line now', JSON.stringify(await ev(`document.querySelector('[data-talk] [role="alert"]')?.textContent ?? null`)));
  for (const s of JSON.parse(await ev(`JSON.stringify(window.__seen)`))) {
    if (s.t >= left) console.log(`  +${s.t - left} ms`, JSON.stringify(s.s), JSON.stringify(s.e));
  }
  writeFileSync(`${dir}/talk-background-${width}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
  ws.close();
} finally {
  chrome.kill();
}
