// The phone assistant on an emulator (AssistSession.kt): Pronis takes the assistant role, opens over
// another app, sends its person to the app for the microphone, answers and reads aloud, closes with Back,
// keeps an answer whose panel was closed, types above the keyboard, opens its chat in the app, and shows
// nothing on a locked phone. The emulator's microphone is silent, so a tap on the face ends the question
// and the fake door says what was heard; assist.mjs covers a real recording.
// Before: fakedoor.py <port> <log>; adb reverse tcp:<port> tcp:<port>; a debug APK built with
// OPENJARVIS_GUEST_DOOR=http://127.0.0.1:<port>, freshly installed (the microphone not yet allowed).
// Usage: node android-assist.mjs <outdir>     (it sets a PIN on the emulator and removes it again)
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const [,, dir] = process.argv;
const APP = 'com.openjarvis.staff';
const serial = execFileSync('adb', ['devices']).toString().split('\n').find((l) => /^emulator-\d+\tdevice/.test(l))?.split('\t')[0];
if (!serial) throw new Error('no emulator: this check changes the assistant and the screen lock, so it never runs on a phone');
const adb = (...args) => execFileSync('adb', ['-s', serial, ...args], { maxBuffer: 1 << 26 });
const sh = (...args) => adb('shell', ...args).toString().trim();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const failed = [];
const check = (name, ok, got) => { console.log(ok ? 'ok  ' : 'FAIL', name, got === undefined ? '' : JSON.stringify(got)); if (!ok) failed.push(name); };
const shot = (name) => writeFileSync(`${dir}/android-assist-${name}.png`, adb('exec-out', 'screencap', '-p'));
const until = async (test, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { if (await test()) return true; await sleep(200); } return false; };
const shown = () => /mShown=true/.test(sh('dumpsys', 'voiceinteraction'));
const press = () => sh('input', 'keyevent', 'KEYCODE_ASSIST');
/** Taps what Android's own screens call `text`. */
const tapText = async (text) => until(() => {
  sh('uiautomator', 'dump', '/sdcard/ui.xml');
  const at = sh('cat', '/sdcard/ui.xml').match(new RegExp(`(?:text|content-desc)="${text}"[^>]*bounds="\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]"`));
  if (!at) return false;
  const [x1, y1, x2, y2] = at.slice(1).map(Number);
  sh('input', 'tap', String((x1 + x2) >> 1), String((y1 + y2) >> 1));
  return true;
});

const port = 9377;
/** Runs code in the page whose address holds `part`: the panel, or the app. */
async function page(part, code) {
  const pid = sh('pidof', APP);
  adb('forward', `tcp:${port}`, `localabstract:webview_devtools_remote_${pid}`);
  const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.url.includes(part) || (part === 'app' && !t.url.includes('/assist/')));
  if (!target) return undefined;
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r, no) => { ws.onopen = r; ws.onerror = no; });
  const got = await new Promise((r) => {
    ws.onmessage = (m) => r(JSON.parse(m.data).result?.result?.value);
    ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression: code, returnByValue: true, awaitPromise: true } }));
  });
  ws.close();
  return got;
}
const panel = (code) => page('/assist/', code).catch(() => undefined);
const phase = () => panel(`document.querySelector('.assist')?.dataset.phase`);
const reach = async (want, ms) => { const ok = await until(async () => (await phase()) === want, ms); check(`reaches ${want}`, ok, ok ? undefined : await phase()); if (!ok) throw new Error('the rest needs this step'); };
const click = (sel) => panel(`document.querySelector('${sel}').click()`);

const unlock = () => until(() => { sh('input', 'keyevent', 'KEYCODE_WAKEUP'); sh('wm', 'dismiss-keyguard'); return /isKeyguardShowing=false/.test(sh('dumpsys', 'window')); });

try {
  await unlock();
  sh('cmd', 'role', 'add-role-holder', 'android.app.role.ASSISTANT', APP);
  check('can be the phone’s assistant', sh('cmd', 'role', 'get-role-holders', 'android.app.role.ASSISTANT') === APP);
  sh('am', 'start', '-a', 'android.settings.SETTINGS');
  await sleep(2000);
  press();
  await reach('no-mic', 30000);
  await click('.assist-help .assist-go');
  check('the app asks for the microphone', await tapText('While using the app'));
  check('the panel left the way', !shown());

  sh('am', 'start', '-a', 'android.settings.SETTINGS');
  await sleep(1500);
  press();
  await reach('listening');
  await sleep(1200);
  shot('1-listening');
  check('the microphone is open', /running/.test(sh('cmd', 'appops', 'get', APP, 'RECORD_AUDIO')));
  await click('.assist-tap');
  await reach('thinking');
  await reach('speaking', 20000);
  await until(() => panel(`document.querySelector('.assist-answer').textContent.includes('jacket')`));
  shot('2-speaking');
  sh('input', 'keyevent', 'KEYCODE_BACK');
  await sleep(1000);
  check('Back closes it', !shown());
  check('and the microphone', !/running/.test(sh('cmd', 'appops', 'get', APP, 'RECORD_AUDIO')));
  check('and nothing is left running in it', (await phase()) === undefined);

  const chats = `Object.keys(JSON.parse(localStorage.getItem('openjarvis-conversations')).conversations).length`;
  const before = await panel(chats);
  press();
  await reach('listening');
  await sleep(1200);
  await click('.assist-tap');
  await reach('thinking');
  sh('input', 'keyevent', 'KEYCODE_BACK');
  await sleep(6000);
  check('the second talk is a chat of its own', (await panel(chats)) === before + 1);
  const kept = `Object.values(JSON.parse(localStorage.getItem('openjarvis-conversations')).conversations).sort((a, b) => b.updatedAt - a.updatedAt)[0].messages.map((m) => m.content).join(' ')`;
  check('an answer whose panel was closed is kept whole', (await panel(kept))?.includes('jacket'));

  press();
  await reach('listening');
  await click('button[aria-label="Type instead"]');
  await sleep(500);
  const box = JSON.parse(await panel(`(() => { const r = document.querySelector('.assist-type input').getBoundingClientRect(); return JSON.stringify([(r.x + r.width / 2) * devicePixelRatio, (r.y + r.height / 2) * devicePixelRatio]); })()`));
  // The page starts under the status bar.
  const top = Number(sh('dumpsys', 'window').match(/statusBars[^\n]*?frame=\[0,0\]\[\d+,(\d+)\]/)?.[1] ?? 0);
  sh('input', 'tap', String(Math.round(box[0])), String(Math.round(box[1] + top)));
  await sleep(1500);
  sh('input', 'text', 'plain%squestion');
  await sleep(500);
  shot('3-keyboard');
  check('the keyboard types into it', (await panel(`document.querySelector('.assist-type input').value`)) ?.toLowerCase() === 'plain question');
  sh('input', 'keyevent', 'KEYCODE_ENTER');
  await until(() => panel(`document.querySelector('.assist-answer')?.textContent.includes('Got both')`));
  await sleep(300);
  shot('4-typed');
  await click('.assist-open');
  check('the app opens on that chat', await until(() => page('app', `document.body.textContent.toLowerCase().includes('plain question') && document.body.textContent.includes('Got both')`).catch(() => false), 30000));
  await sleep(6000); // the app's first picture takes seconds without a graphics card
  shot('5-in-the-app');

  // The app in front, the panel over it: what the panel writes shows behind it at once.
  press();
  await reach('listening');
  await sleep(1200);
  await click('.assist-tap');
  await reach('speaking', 20000);
  check('the app behind it has the new chat', await until(async () => (await page('app', chats)) > before + 1 && page('app', `[...document.querySelectorAll('*')].filter((e) => !e.children.length && e.textContent === 'What is on today?').length >= 3`), 8000));
  sh('input', 'keyevent', 'KEYCODE_SLEEP');
  await sleep(1500);
  check('the screen going off closes it', !shown());
  await unlock();
  await sleep(1500);

  await page('app', `history.pushState({}, '', '/settings'); dispatchEvent(new PopStateEvent('popstate'))`);
  await until(() => page('app', `[...document.querySelectorAll('h3')].some((h) => h.textContent === 'Phone assistant')`).catch(() => false));
  await page('app', `[...document.querySelectorAll('h3')].find((h) => h.textContent === 'Phone assistant').scrollIntoView()`);
  await sleep(600);
  shot('6-settings');
  check('Settings says Pronis is the assistant', await page('app', `document.body.textContent.includes('Pronis is your phone’s assistant')`));
  await page('app', `[...document.querySelectorAll('button')].find((b) => b.textContent === 'Change').click()`);
  await sleep(2500);
  shot('7-android-page');
  check('Change opens Android’s page for it', /com\.android\.settings|permissioncontroller/.test(sh('dumpsys', 'activity', 'activities').match(/topResumedActivity[^\n]*/)?.[0] ?? ''));

  sh('locksettings', 'set-pin', '1234');
  sh('input', 'keyevent', 'KEYCODE_SLEEP');
  await sleep(1500);
  sh('input', 'keyevent', 'KEYCODE_WAKEUP');
  await sleep(1500);
  press();
  await sleep(2500);
  check('a locked phone neither listens nor shows a chat', [undefined, 'locked'].includes(await phase()), await phase());
  shot('8-locked');
  await click('.assist-help .assist-go');
  await sleep(2500);
  shot('9-pin'); // Android keeps its PIN page out of pictures
  check('Unlock makes way for the PIN', !shown());
  sh('input', 'text', '1234');
  sh('input', 'keyevent', 'KEYCODE_ENTER');
  await reach('listening');
  shot('10-unlocked');
} finally {
  try { sh('locksettings', 'clear', '--old', '1234'); await unlock(); } catch {}
  adb('forward', '--remove', `tcp:${port}`);
}
console.log(failed.length ? `FAIL: ${failed.length} (${failed.join(', ')})` : 'PASS');
process.exit(failed.length ? 1 : 0);
