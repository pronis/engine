// The one-tap update on an emulator: the installed APK (version N) finds N+1 on a fake door,
// downloads it, checks it and hands it to Android's installer; the check presses the installer's
// own Update button and reads the version Android then has. With BAD=1 the manifest's checksum is
// wrong and the app must refuse to install. The fake door is `fakeupdates.py <port> <dir>`, <dir>
// holding `updates/` as `guest-updates.py android N+1 http://127.0.0.1:<port> <apk> <out>
// owner` wrote it; the APK must be built with that door (OPENJARVIS_GUEST_DOOR) and
// `adb reverse tcp:<port> tcp:<port>` run first. Unsandboxed.
// Usage: node android-update.mjs <devtools port> <package>
import { execFileSync } from 'node:child_process';

const [,, port, pkg] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const adb = (...a) => execFileSync('adb', a).toString();
const version = () => adb('shell', 'dumpsys', 'package', pkg).match(/versionName=(\S+)/)?.[1];
const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
ws.addEventListener('message', (e) => { const m = JSON.parse(e.data); if (m.id) pending.get(m.id)?.(m); });
// Rejects after 5 s: once Android replaces the app, its page never answers.
const ev = async (expression) => (await Promise.race([
  send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }),
  sleep(5000).then(() => { throw new Error('page gone'); }),
])).result?.result?.value;
// Taps a button on Android's own screens (settings, installer), found by its text.
const tapText = (re) => {
  adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml');
  const node = [...adb('shell', 'cat', '/sdcard/ui.xml').matchAll(/<node [^>]*>/g)].map((m) => m[0])
    .find((n) => re.test(n.match(/ text="([^"]*)"/)?.[1] ?? '') && /enabled="true"/.test(n));
  const b = node?.match(/bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"/);
  if (!b) return false;
  adb('shell', 'input', 'tap', String((+b[1] + +b[3]) >> 1), String((+b[2] + +b[4]) >> 1));
  return true;
};
const button = (re) => `[...document.querySelectorAll('button')].find((b) => ${re}.test(b.textContent))`;

console.log('installed version', version());
// The APK's CSP allows https: only and the fake door is plain http: lift it for the check, as
// android-talk.mjs does, and reload so the page runs under it.
await send('Page.enable');
await send('Page.setBypassCSP', { enabled: true });
await send('Page.reload');
await sleep(5000);
// The check is Settings' "Check now"; its button then offers the update.
await ev(`history.pushState({}, '', '/settings'); dispatchEvent(new PopStateEvent('popstate'))`);
await sleep(3000);
await ev(`${button('/Check now/')}?.click()`);
for (let i = 0; i < 20 && !(await ev(`!!${button('/Update to version/')}`)); i++) await sleep(500);
console.log('offered', await ev(`${button('/Update to version/')}?.textContent ?? null`));
const states = [];
await ev(`addEventListener('pronis-update', (e) => (window.__upd ||= []).push(e.detail.state + (e.detail.detail ? ': ' + e.detail.detail : '')))`);
// Android asks once whether this app may install apps; the app opens that settings screen and says
// so (Android 15 shows it as Settings' SpaActivity, so any Settings screen in focus counts). The check reads what it said, grants it as the person would, comes back and taps again.
await ev(`${button('/Update to version/')}.click()`);
await sleep(2500);
const first = await ev(`JSON.stringify(window.__upd || [])`).catch(() => '[]');
console.log('first tap', first, 'settings screen open', adb('shell', 'dumpsys', 'activity', 'top').includes('ManageAppExternalSources') || /unknown|external|com\.android\.settings\//i.test(adb('shell', 'dumpsys', 'window', 'displays').match(/mCurrentFocus=.*$/m)?.[0] ?? ''));
if (first.includes('permission')) {
  adb('shell', 'appops', 'set', pkg, 'REQUEST_INSTALL_PACKAGES', 'allow');
  adb('shell', 'input', 'keyevent', 'KEYCODE_BACK');
  await sleep(2500);
  await ev(`window.__upd = []; ${button('/Update to version|Allow installing/')}?.click()`);
}
const before = version();
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  if (tapText(/^(Update|Install)$/i)) { console.log('pressed the installer\'s Update'); break; }
  const upd = await ev(`JSON.stringify(window.__upd || [])`).catch(() => null);
  if (upd && upd.includes('failed')) break;
}
await sleep(8000);
try { states.push(...JSON.parse(await ev(`JSON.stringify(window.__upd || [])`))); } catch { states.push('(page gone: the app was replaced)'); }
console.log('progress the page heard', JSON.stringify(states));
console.log('version before', before, 'after', version());
ws.close();
process.exit(0);
