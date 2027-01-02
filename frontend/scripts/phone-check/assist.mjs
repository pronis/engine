// The phone assistant's panel (assist.html) in a headless page with a real microphone input: a spoken
// question is heard, its end noticed, written down, answered and read aloud by the fake door, and each
// state is shot. It starts a fakedoor.py of its own, so several journeys can run side by side. Needs espeak-ng,
// ffmpeg and a public build of the panel: VITE_REMOTE_AGENT=1 npm run build:assist -- --outDir <dist>/assist
// Usage: node assist.mjs <chrome> <dist> <outdir> [journey] [dark|light] [width] [height]
// Journeys: talk (default), silent (nobody speaks), typed, approve, locked, nomic, nodoor, sttoff, ttsoff, away,
// car (the question is asked over a car's rumble), deaf (the voice detector does not load).
import { execFileSync, spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { extname, join } from 'node:path';

const [,, chrome, dist, dir, journey = 'talk', theme = 'dark', w = '412', h = '915'] = process.argv;
const work = mkdtempSync(join(tmpdir(), 'assist-check-'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const failed = [];
const check = (name, ok, got) => { console.log(ok ? 'ok  ' : 'FAIL', name, got === undefined ? '' : JSON.stringify(got)); if (!ok) failed.push(name); };

// One second of room noise, a question, then eight seconds of room noise: Chrome plays it as the microphone.
const wav = join(work, 'mic.wav');
execFileSync('espeak-ng', ['-w', join(work, 'q.wav'), 'What is on today?']);
execFileSync('ffmpeg', ['-v', 'error', '-i', join(work, 'q.wav'), '-f', 'lavfi', '-i', journey === 'car' ? 'anoisesrc=c=brown:a=0.5:r=48000:d=12' : 'anoisesrc=a=0.003:r=48000:d=12', '-filter_complex',
  journey === 'silent' ? '[1:a]anull[a]' : '[0:a]aresample=48000,adelay=1000,apad=whole_dur=12[q];[1:a][q]amix=inputs=2:normalize=0[a]',
  '-map', '[a]', '-ac', '1', '-ar', '48000', wav]);

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm' };
// What lies under the panel on the phone: another app's page.
const under = '<meta name="viewport" content="width=device-width"><body style="margin:0;height:100vh;background:#e9e4da;font:18px sans-serif;color:#333"><div style="padding:60px 24px">A page in another app, with a line of text that runs to the edge of the screen and back.<div style="height:260px;margin:20px 0;background:#b9c7b4"></div>More of that page.<div style="height:260px;margin:20px 0;background:#c9a98f"></div></div><iframe allow="microphone;autoplay" src="/assist/assist.html" style="position:fixed;inset:0;width:100%;height:100%;border:0;background:rgba(0,0,0,.35);color-scheme:' + theme + '"></iframe>';
const server = createServer((req, res) => {
  const path = new URL(req.url, 'http://x').pathname;
  const file = join(dist, path);
  if (path === '/under') { res.writeHead(200, { 'content-type': 'text/html' }); return res.end(under); }
  if (!existsSync(file) || !extname(path) || (journey === 'deaf' && path.includes('/vad/'))) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'content-type': MIME[extname(file)] ?? 'application/octet-stream' });
  res.end(readFileSync(file));
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const origin = `http://127.0.0.1:${server.address().port}`;
const probe = createServer().listen(0, '127.0.0.1');
await new Promise((r) => probe.on('listening', r));
const doorPort = probe.address().port;
await new Promise((r) => probe.close(r));
const doorlog = join(work, 'door.log');
writeFileSync(doorlog, '');
const fake = journey === 'away' ? null : spawn('setpriv', ['--pdeathsig', 'KILL', '--', 'python3', join(import.meta.dirname, 'fakedoor.py'), String(doorPort), doorlog],
  { stdio: 'ignore', env: { ...process.env, ...(journey === 'sttoff' && { STT: 'off' }), ...(journey === 'ttsoff' && { TTS: 'off' }) } });
const proc = spawn('setpriv', ['--pdeathsig', 'KILL', '--', chrome, '--headless', '--no-sandbox', '--disable-gpu', '--hide-scrollbars', '--remote-debugging-port=0', `--user-data-dir=${work}/p`,
  '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${wav}%noloop`, '--autoplay-policy=no-user-gesture-required', 'about:blank'], { stdio: 'ignore' });
try {
  const active = join(work, 'p', 'DevToolsActivePort');
  for (let i = 0; i < 100 && !existsSync(active); i++) await sleep(100);
  const port = readFileSync(active, 'utf8').split('\n')[0];
  const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.method === 'Runtime.exceptionThrown') check('no script error', false, m.params.exceptionDetails.exception?.description?.slice(0, 300));
    pending.get(m.id)?.(m);
  });
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async (code) => (await send('Runtime.evaluate', { expression: `(() => { const win = frames[0], doc = win.document; return (${code}); })()`, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const shot = async (name) => writeFileSync(`${dir}/assist-${journey}-${name}-${theme}-${w}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
  const phase = () => ev(`doc.querySelector('.assist')?.dataset.phase`);
  const until = async (test, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { if (await test()) return true; await sleep(50); } return false; };
  const reach = async (want, ms) => { const ok = await until(async () => (await phase()) === want, ms); check(`reaches ${want}`, ok, ok ? undefined : await phase()); };
  const click = (label) => ev(`doc.querySelector('button[aria-label="${label}"]').click()`);
  const text = (sel) => ev(`doc.querySelector('${sel}')?.textContent ?? null`);
  const door = () => readFileSync(doorlog, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: Number(w), height: Number(h), deviceScaleFactor: 2, mobile: true });
  const how = { locked: journey === 'locked', mic: journey !== 'nomic' };
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    localStorage.setItem('openjarvis-settings', JSON.stringify({ theme: '${theme}' }));
    ${journey === 'nodoor' ? '' : `localStorage.setItem('pronis-door', 'http://127.0.0.1:${doorPort}');`}
    window.calls = [];
    window.PronisAssist = { ready() { calls.push('ready'); window.pronisAssist.show(${JSON.stringify(how)}); }, close() { calls.push('close'); }, open(p) { calls.push('open ' + p); }, askMic() { calls.push('askMic'); }, unlock() { calls.push('unlock'); }, asked() { calls.push('asked'); } };` });
  await send('Page.navigate', { url: `${origin}/under` });
  await until(async () => !!(await phase()));
  const asked = door;

  if (journey === 'talk' || journey === 'ttsoff') {
    await reach('listening');
    await sleep(1500);
    await shot('1-listening');
    await reach('writing');
    await shot('2-writing');
    await reach('thinking');
    await sleep(900);
    check('names the tool at work', (await text('.assist-line')) === 'Using calendar list', await text('.assist-line'));
    await shot('3-thinking');
    check('shows what was said', (await text('.assist-question')) === 'What is on today?');
    if (journey === 'talk') {
      await reach('speaking');
      await sleep(1200);
      await shot('4-speaking');
      await until(async () => (await text('.assist-answer'))?.includes('jacket'));
      await sleep(500);
      await shot('5-speaking-whole');
      await reach('listening', 60000);
      await shot('6-follow-up');
      const said = asked().filter((r) => r.tts).map((r) => r.tts);
      check('reads the whole answer, in few requests', said.length >= 2 && said.length <= 3 && said.join(' ').includes('jacket') && !said.join(' ').includes('**'), said);
      // The microphone plays the question again: a follow-up, stopped with a tap on the face.
      await reach('thinking');
      await sleep(300);
      await click('Stop the answer');
      await reach('rest');
      await sleep(2000);
      check('stays stopped', (await phase()) === 'rest', await phase());
    } else {
      await reach('rest', 20000);
      check('says why it is silent', (await text('.assist-note'))?.startsWith('Could not read this aloud'), await text('.assist-note'));
      check('shows the answer', (await text('.assist-answer'))?.includes('jacket'));
    }
    await shot('7-rest');
    await ev(`doc.querySelector('.assist-open').click()`);
    const open = (await ev('win.calls')).at(-1);
    const chats = JSON.parse(await ev(`win.localStorage.getItem('openjarvis-conversations')`) ?? '{}').conversations ?? {};
    check('opens the chat it kept', /^open \/chat\//.test(open) && chats[open.slice(11)]?.messages.length === (journey === 'talk' ? 4 : 2), open);
  } else if (journey === 'car') {
    await reach('listening');
    await reach('writing', 6000);
    await reach('thinking');
    check('sent one question', asked().filter((r) => r.stt).length === 1);
  } else if (journey === 'deaf') {
    await reach('listening');
    check('says a tap sends it', await until(async () => (await text('.assist-line')) === 'Listening. Tap the face when you are done'), await text('.assist-line'));
    await shot('1-listening');
    await sleep(8000);
    check('keeps listening', (await phase()) === 'listening', await phase());
    await click('Send what I said');
    await reach('thinking');
  } else if (journey === 'silent') {
    await reach('listening');
    await reach('rest', 12000);
    check('asked nothing', asked().length === 0);
    await shot('rest');
  } else if (journey === 'typed') {
    await reach('listening');
    await click('Type instead');
    await sleep(300);
    await send('Input.insertText', { text: 'What is on today, in short?' });
    await sleep(200);
    await shot('1-typing');
    await ev(`doc.querySelector('.assist-type').requestSubmit()`);
    await reach('thinking');
    await reach('rest', 20000);
    await shot('2-answered');
    check('a typed question is not read aloud', !asked().some((r) => r.tts || r.stt));
    await click('Close');
    check('closes', (await ev('win.calls')).at(-1) === 'close');
  } else if (journey === 'approve') {
    await reach('listening');
    await click('Type instead');
    await sleep(300);
    await send('Input.insertText', { text: 'Please send the landlord a mail' });
    await ev(`doc.querySelector('.assist-type').requestSubmit()`);
    check('asks', await until(async () => !!(await text('.assist-approval'))));
    await shot('1-asks');
    await ev(`doc.querySelector('.assist-approval .assist-go').click()`);
    await reach('rest', 20000);
    check('approved at the door', asked().some((r) => r.approve));
    await shot('2-done');
  } else if (journey === 'sttoff' || journey === 'away') {
    await reach('listening');
    await reach('rest');
    await sleep(200);
    check('says why', !!(await text('.assist-note')), await text('.assist-note'));
    await shot('rest');
  } else {
    await sleep(600);
    check('microphone stays closed', (await phase()) !== 'listening', await phase());
    await shot('state');
    if (journey === 'locked') { await ev(`doc.querySelector('.assist-help .assist-go').click()`); check('Unlock asks Android', (await ev('win.calls')).at(-1) === 'unlock'); }
  }
  check('nothing wider than the screen', (await ev(`JSON.stringify([...doc.querySelectorAll('.assist *')].filter((e) => e.getBoundingClientRect().right > win.innerWidth + 1).map((e) => e.className))`)) === '[]');
  check('every button can be hit by a thumb', (await ev(`JSON.stringify([...doc.querySelectorAll('button')].filter((b) => b.offsetWidth < 44 || b.offsetHeight < 44).map((b) => b.textContent))`)) === '[]');
  // Hidden, the panel holds nothing.
  await ev('win.pronisAssist.hide()');
  await sleep(200);
  check('hidden, nothing is left', (await ev(`doc.querySelector('.assist')`)) === null);
  ws.close();
} finally { proc.kill(); fake?.kill(); server.close(); await sleep(200); rmSync(work, { recursive: true, force: true }); }
console.log(failed.length ? `FAIL: ${failed.length} (${failed.join(', ')})` : `PASS: ${journey} ${theme}`);
process.exit(failed.length ? 1 : 0);
