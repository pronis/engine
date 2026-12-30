// The owner build's Talk page editing the last question, against faketalk.py <port> <log>: ask,
// wait for the answer, then print how many edit buttons show (only the last question has one),
// edit it, send, and print the frame the socket got, the questions left and the new answer.
// Usage: node talk-edit.mjs <chrome> <url of /talk> <outdir> <log> [width]
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [,, chromePath, url, dir, log, width = '412'] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cdpPort = 9300 + Math.floor(Math.random() * 500);
const chrome = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chromePath, '--headless', '--no-sandbox', `--remote-debugging-port=${cdpPort}`,
  `--user-data-dir=${mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'talk-edit-'))}`, `--window-size=${width},915`, 'about:blank'], { stdio: 'ignore' });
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
  const type = (selector, text) => ev(`(async () => {
    const ta = document.querySelector(${JSON.stringify(selector)});
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, ${JSON.stringify(text)});
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
  })()`);
  const thread = `document.querySelector('[data-talk-thread]')`;
  const answered = async (n) => {
    for (let i = 0; i < 80 && (await ev(`(${thread}?.textContent.match(/heard you/g) ?? []).length`)) < n; i++) await sleep(250);
    await sleep(1000);
  };
  await send('Page.navigate', { url });
  for (let i = 0; i < 60 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(250);
  await type('textarea', 'What time is it?');
  await ev(`document.querySelector('button[aria-label="Send"]').click()`);
  await answered(1);
  const pencils = `[...document.querySelectorAll('[data-talk-thread] button[aria-label="Edit message"]')]`;
  console.log('edit buttons', await ev(`${pencils}.length`), 'on', JSON.stringify(await ev(`${pencils}.map((b) => b.parentElement.textContent.trim())`)));
  await ev(`${pencils}[0].click()`);
  await sleep(300);
  await type('textarea[aria-label="Edit your question"]', 'What time is it in Tokyo?');
  await ev(`[...document.querySelectorAll('[data-talk-thread] button')].find((b) => b.textContent.trim() === 'Send').click()`);
  await sleep(500);
  console.log('edit buttons while answering', await ev(`${pencils}.length`));
  await answered(1);
  const sent = readFileSync(log, 'utf8').trim().split('\n').map((l) => JSON.parse(l)).filter((f) => f.type === 'chat.regenerate');
  console.log('chat.regenerate frames', sent.length, 'last question', JSON.stringify(sent.at(-1)?.messages.at(-1)));
  console.log('questions shown', JSON.stringify(await ev(`[...document.querySelectorAll('[data-talk-thread] [dir="auto"]')].map((e) => e.textContent.trim()).filter((t) => t.endsWith('?'))`)));
  console.log('answers shown', await ev(`(${thread}?.textContent.match(/heard you/g) ?? []).length`));
  console.log('edit buttons after', await ev(`${pencils}.length`));
  writeFileSync(`${dir}/talk-edit-${width}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
  ws.close();
} finally {
  chrome.kill();
}
