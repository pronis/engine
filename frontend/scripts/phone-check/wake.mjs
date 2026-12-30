// "hey jarvis" in the built chat page, headless, with every /v1 call stubbed: no backend, no real microphone.
//   node scripts/phone-check/wake.mjs <chrome-headless-shell> <dist dir> <in.wav> [wake|press]
// wake: the WAV says "hey jarvis", a request, then goes quiet. Expect the mic lit after the phrase, unlit after the
//       quiet, and one /v1/chat/completions carrying the stubbed transcript as the user message, with no press.
// press: the mic is pressed before the phrase. Expect it to stay lit well past the quiet (a press is never stopped by silence).
// Make the WAV with voice's Kokoro (see voice/web/check.py): 16 kHz mono s16 of 4 s low noise, "Hey Jarvis.",
// 0.6 s noise, "What is on my calendar today?", 8 s low noise.
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { createReadStream, existsSync, mkdtempSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { extname, join } from 'node:path';

const [,, chrome, dist, wav, mode = 'wake'] = process.argv;
const TRANSCRIPT = 'what is on my calendar today';
const types = { '.js': 'text/javascript', '.html': 'text/html', '.css': 'text/css', '.wasm': 'application/wasm', '.json': 'application/json' };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const server = createServer((q, r) => {
  let p = join(dist, decodeURIComponent(q.url.split('?')[0]));
  if (!existsSync(p) || statSync(p).isDirectory()) p = join(dist, 'index.html');
  r.writeHead(200, { 'content-type': types[extname(p)] || 'application/octet-stream' });
  createReadStream(p).pipe(r);
}).listen(0, '127.0.0.1');
await new Promise((r) => server.once('listening', r));
const profile = mkdtempSync(join(tmpdir(), 'wake-check-'));
const port = 9400 + Math.floor(Math.random() * 400);
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', '--mute-audio', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
  `--use-file-for-fake-audio-capture=${wav}`, `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
let code = 1;
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    await sleep(200);
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch {}
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map(); const chat = []; const speech = [];
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id) return pending.get(m.id)?.(m);
    if (m.method !== 'Fetch.requestPaused') return;
    const { requestId, request } = m.params;
    const path = new URL(request.url).pathname;
    let body = {}; let type = 'application/json';
    if (path.endsWith('/speech/health')) body = { available: true };
    else if (path.endsWith('/speech/transcribe')) { speech.push(path); body = { text: TRANSCRIPT, language: 'en' }; }
    else if (path.endsWith('/v1/models')) body = { data: [{ id: 'stub-model', object: 'model' }] };
    else if (path.endsWith('/chat/completions')) {
      chat.push(JSON.parse(request.postData ?? '{}'));
      type = 'text/event-stream';
      body = 'data: {"choices":[{"delta":{"content":"ok"},"index":0}]}\n\ndata: [DONE]\n\n';
    }
    send('Fetch.fulfillRequest', { requestId, responseCode: 200, responseHeaders: [{ name: 'content-type', value: type }],
      body: Buffer.from(typeof body === 'string' ? body : JSON.stringify(body)).toString('base64') });
  });
  const ev = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
  await send('Page.enable');
  await send('Fetch.enable', { patterns: [{ urlPattern: '*/v1/*' }] });
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    localStorage.setItem('openjarvis-settings', JSON.stringify({ speechEnabled: true, speechDefaultOn: true, wakeEnabled: true, wakeQuietS: 4 }));
    const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (c) => { const s = await real(c); window.__t0 ??= performance.now(); return s; };` });
  await send('Page.navigate', { url: `http://127.0.0.1:${server.address().port}/` });
  const lit = `!!document.querySelector('button[style*="pulse"]')`;
  const now = `(performance.now() - (window.__t0 ?? performance.now())) / 1000`;
  const edges = []; let last = null; let pressed = false;
  const until = mode === 'press' ? 14 : 20;
  for (let i = 0; i < 400; i++) {
    const [on, t] = [await ev(lit), await ev(now)];
    if (on !== last) { edges.push([on ? 'lit' : 'unlit', +t.toFixed(1)]); last = on; }
    // the press lands before the phrase, so the wake is declined: only the press owns this recording
    if (mode === 'press' && !pressed && t > 1.5) {
      pressed = true;
      await ev(`[...document.querySelectorAll('button')].find((b) => b.querySelector('path[d^="M5 3a3"]'))?.click()`);
    }
    if (t > until) break;
    if (mode === 'wake' && edges.length >= 3 && chat.length) break;
    await sleep(100);
  }
  const user = chat[0]?.messages?.filter((m) => m.role === 'user').at(-1)?.content;
  console.log(JSON.stringify({ mode, edges, chatRequests: chat.length, userMessage: user, transcribeCalls: speech.length }));
  code = mode === 'wake'
    ? (edges.some((e) => e[0] === 'lit') && edges.at(-1)[0] === 'unlit' && chat.length === 1 && String(user).includes(TRANSCRIPT) ? 0 : 1)
    : (edges.at(-1)?.[0] === 'lit' ? 0 : 1);
  console.log(code === 0 ? 'PASS' : 'FAIL');
} finally {
  proc.kill(); server.close(); await sleep(500); rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
}
process.exit(code);
