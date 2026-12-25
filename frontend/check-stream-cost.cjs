// How much CPU the chat page spends while an answer streams, in a long conversation.
//
//   DIST=<built frontend> CHROME=<chrome-headless-shell> node check-stream-cost.cjs
//
// A friend's phone heated on the website while answers streamed (2026-12-24): the
// page re-rendered and re-parsed the whole chat many times a second, even while a
// research run sent nothing. This serves the built app beside a stub engine, opens
// a conversation of 40 earlier answers with markdown and unlabelled code, sends a
// message, and streams the reply after a silent wait like research's. CPU is slowed
// 4x to stand in for a phone. It prints the page's script and task time per second
// for the silent wait and for the streaming part; run it on two builds to compare.
// Headless only, throwaway profile, killed in the same process.
// THROTTLE (default 4) sets the CPU slowdown; START_MS and FINISH_MS bound the waits
// for the first and last streamed word. lagMs is how long after the stream ended the
// page showed its last word.
//
// What running it taught (2026-12-25, Galaxy Book, THROTTLE=1): before the fix the page
// spent 998 ms of every second scripting during the silent wait and took about twelve
// minutes to show a ten-second stream, its main thread too busy to answer DevTools;
// after it, 2 ms during the wait, 94 ms while streaming, the last word 75 ms late.
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { spawn } = require('node:child_process');

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };
const freePort = () => new Promise((res) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const json = (resp, body, code = 200) => { resp.writeHead(code, { 'content-type': 'application/json' }); resp.end(JSON.stringify(body)); };

const WAIT_MS = 6000;
const CHUNKS = 400;
const CHUNK_MS = 25;

function seed() {
  const answer = (i) => `## Answer ${i}\n\nSome **bold** text, a [link](https://example.org/${i}) and a list:\n\n- one\n- two\n- three\n\n\`\`\`\nfunction f${i}(x) {\n  const y = x * ${i};\n  return y + 1;\n}\n\`\`\`\n\n| a | b |\n|---|---|\n| ${i} | ${i * 2} |\n`.repeat(3);
  const messages = [];
  for (let i = 0; i < 40; i++) {
    messages.push({ id: `u${i}`, role: 'user', content: `Question ${i}`, timestamp: i * 2 });
    messages.push({ id: `a${i}`, role: 'assistant', content: answer(i), timestamp: i * 2 + 1 });
  }
  const conv = { id: 'c1', title: 'Long chat', createdAt: 1, updatedAt: 2, model: 'stub-model', messages };
  return JSON.stringify({ version: 1, conversations: { c1: conv }, activeId: 'c1' });
}

function stubEngine(dist, port) {
  const srv = http.createServer((req, resp) => {
    const url = new URL(req.url, 'http://x');
    const key = `${req.method} ${url.pathname}`;
    if (key === 'GET /health') return json(resp, { status: 'ok' });
    if (key === 'GET /v1/models') return json(resp, { object: 'list', data: [{ id: 'stub-model', object: 'model', created: 0, owned_by: 'check' }] });
    if (key === 'POST /v1/chat/completions') {
      req.resume();
      resp.writeHead(200, { 'content-type': 'text/event-stream' });
      resp.write(': waiting\n\n');
      (async () => {
        await sleep(WAIT_MS);
        for (let i = 0; i < CHUNKS && !resp.destroyed; i++) {
          const text = i % 40 === 0 ? `\n\nParagraph ${i / 40} with \`code\` and ` : `word${i} `;
          resp.write(`data: ${JSON.stringify({ choices: [{ delta: { content: text } }] })}\n\n`);
          await sleep(CHUNK_MS);
        }
        resp.write(`data: ${JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] })}\n\ndata: [DONE]\n\n`);
        resp.end();
      })();
      return;
    }
    if (/^\/(v1|health|api)(\/|$)/.test(url.pathname)) { resp.writeHead(503); resp.end(); return; }
    let file = path.join(dist, url.pathname);
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist, 'index.html');
    resp.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream' });
    fs.createReadStream(file).pipe(resp);
  });
  return new Promise((res) => srv.listen(port, '127.0.0.1', () => res(srv)));
}

class Cdp {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); this.events = []; ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id) { const p = this.pending.get(msg.id); this.pending.delete(msg.id); msg.error ? p.reject(new Error(msg.error.message)) : p.resolve(msg.result); } else this.events.push(msg); }; }
  send(method, params = {}) { const id = ++this.id; this.ws.send(JSON.stringify({ id, method, params })); return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject })); }
  async eval(expression) { const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text); return r.result.value; }
  async goto(url) { this.events = []; await this.send('Page.navigate', { url }); for (let i = 0; i < 100; i++) { if (this.events.some((e) => e.method === 'Page.loadEventFired')) break; await sleep(100); } await sleep(2000); }
  async until(expression, ms = 30000) { for (let t = 0; t < ms; t += 200) { if (await this.eval(expression)) return true; await sleep(200); } return false; }
  async cpu() { const { metrics } = await this.send('Performance.getMetrics'); const m = Object.fromEntries(metrics.map((x) => [x.name, x.value])); return { script: m.ScriptDuration, task: m.TaskDuration, at: Date.now() }; }
}

const perSecond = (a, b) => ({ script: Math.round(((b.script - a.script) * 1000) / ((b.at - a.at) / 1000)), task: Math.round(((b.task - a.task) * 1000) / ((b.at - a.at) / 1000)) });

(async () => {
  const [port, cdpPort] = [await freePort(), await freePort()];
  const srv = await stubEngine(process.env.DIST, port);
  const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || '/tmp', 'oj-chrome-'));
  const chrome = spawn(process.env.CHROME, [
    '--headless=old', '--no-sandbox', '--disable-crash-reporter', '--ozone-platform=headless',
    '--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--in-process-gpu', '--hide-scrollbars',
    '--window-size=412,915', `--user-data-dir=${profile}`, `--remote-debugging-port=${cdpPort}`, 'about:blank',
  ], { stdio: 'ignore' });
  let code = 1;
  try {
    let targets = [];
    for (let i = 0; i < 100 && !targets.length; i++) {
      await sleep(200);
      try { targets = (await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json()).filter((t) => t.type === 'page'); } catch {}
    }
    if (!targets.length) throw new Error('chrome never exposed a page target');
    const ws = new WebSocket(targets[0].webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    const cdp = new Cdp(ws);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Performance.enable');
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: `if (!sessionStorage.getItem('seeded')) { localStorage.setItem('openjarvis-conversations', ${JSON.stringify(seed())}); localStorage.setItem('openjarvis-optin-seen', 'true'); sessionStorage.setItem('seeded', '1'); }` });
    await cdp.goto(`http://127.0.0.1:${port}/`);
    await cdp.eval(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'No Thanks')?.click()`);
    if (!(await cdp.until(`document.body.textContent.includes('Answer 39')`, 10000))) throw new Error('the seeded conversation never showed');
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: Number(process.env.THROTTLE || 4) });
    await sleep(1000);
    const idle0 = await cdp.cpu();
    await sleep(3000);
    const idle1 = await cdp.cpu();

    await cdp.eval(`document.querySelector('textarea').focus()`);
    await cdp.send('Input.insertText', { text: 'Tell me more' });
    for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', { type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: type === 'keyDown' ? '\r' : undefined });
    await sleep(1000);
    const wait0 = await cdp.cpu();
    await sleep(WAIT_MS - 2000);
    const wait1 = await cdp.cpu();
    if (!(await cdp.until(`document.body.textContent.includes('word5')`, Number(process.env.START_MS || 30000)))) throw new Error('the reply never started: ' + JSON.stringify(await cdp.eval(`({ box: document.querySelector('textarea')?.value, sent: document.body.textContent.includes('Tell me more'), tail: document.body.textContent.slice(-300) })`)));
    const stream0 = await cdp.cpu();
    const streamEnd = Date.now() + CHUNKS * CHUNK_MS;
    await sleep((CHUNKS * CHUNK_MS) * 0.6);
    const stream1 = await cdp.cpu();
    // The last word is shown once the page has caught up with the stream: a busy page lags behind it.
    if (!(await cdp.until(`document.body.textContent.includes('word${CHUNKS - 1}')`, Number(process.env.FINISH_MS || 900000)))) throw new Error('the reply never finished: ' + JSON.stringify(await cdp.eval(`(() => { const t = document.body.textContent; const m = t.match(/word(\\d+)/g) || []; return { lastWord: m[m.length - 1], words: m.length }; })()`)));
    const lag = Date.now() - streamEnd;

    const report = { idle: perSecond(idle0, idle1), silentWait: perSecond(wait0, wait1), streaming: perSecond(stream0, stream1), lagMs: Math.max(0, lag) };
    console.log(`stream cost (ms of CPU per second, CPU slowed ${process.env.THROTTLE || 4}x): ${JSON.stringify(report)}`);
    code = 0;
  } catch (err) {
    console.log(`FAIL: ${err.message}`);
  } finally {
    const exited = new Promise((res) => chrome.once('exit', res));
    chrome.kill('SIGKILL');
    await exited;
    srv.closeAllConnections();
    srv.close();
    try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch {}
  }
  process.exit(code);
})();
