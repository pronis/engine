// The installed owner APK's Talk page against faketalk.py. The door URL is baked into the APK, so
// its WebSocket to <door>/talk is pointed at the fake through a WebSocket wrapper injected before the
// page loads, and every HTTP request to the door is answered by the fake (DevTools Fetch), as in
// android-document.mjs; no real door or login is touched. Run `adb reverse tcp:<port> tcp:<port>` first.
// Usage: node android-talk.mjs <devtools port> <door origin> <fake port> <outdir> <chatlog>
import { readFileSync, writeFileSync } from 'node:fs';

const [,, port, door, fakePort, dir, chatlog] = process.argv;
const fake = `http://127.0.0.1:${fakePort}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
ws.addEventListener('message', async (e) => {
  const m = JSON.parse(e.data);
  if (m.id) return pending.get(m.id)?.(m);
  if (m.method !== 'Fetch.requestPaused') return;
  const { requestId, request } = m.params;
  try {
    const res = await fetch(fake + request.url.slice(door.length), { method: request.method, headers: request.headers, body: request.postData });
    send('Fetch.fulfillRequest', { requestId, responseCode: res.status, body: Buffer.from(await res.arrayBuffer()).toString('base64'),
      responseHeaders: [...res.headers].map(([name, value]) => ({ name, value })) });
  } catch { send('Fetch.failRequest', { requestId, errorReason: 'ConnectionRefused' }); }
});
const ev = async (expression) => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
const shot = async (name) => writeFileSync(`${dir}/${name}.png`, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64'));
const wsDoor = door.replace(/^http/, 'ws');
await send('Page.enable');
// The APK's CSP allows wss: only (the real door); the fake is plain ws:, so the check lifts it.
await send('Page.setBypassCSP', { enabled: true });
await send('Page.addScriptToEvaluateOnNewDocument', { source: `(() => {
  const Real = window.WebSocket;
  window.__talkUrls = [];
  window.WebSocket = function (url, protocols) {
    window.__talkUrls.push(String(url));
    return new Real(String(url).replace(${JSON.stringify(wsDoor)}, 'ws://127.0.0.1:${fakePort}'), protocols);
  };
  Object.assign(window.WebSocket, Real);
  window.WebSocket.prototype = Real.prototype;
})()` });
await send('Fetch.enable', { patterns: [{ urlPattern: `${door}/*` }] });
await ev(`localStorage.setItem('openjarvis-settings', JSON.stringify(
  { ...JSON.parse(localStorage.getItem('openjarvis-settings') || '{}'), shareReviews: 'off' }))`);
await send('Page.reload');
await sleep(8000);
await ev(`document.querySelector('button[aria-label="Menu"]')?.click()`);
await sleep(800);
console.log('sidebar Talk entry', await ev(`[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Talk')`));
await shot('android-talk-sidebar');
await ev(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Talk').click()`);
await sleep(800);
console.log('path', await ev(`location.pathname`));
const thread = `document.querySelector('[data-talk-thread]')`;
for (let i = 0; i < 40 && !(await ev(`${thread}?.children.length >= 2`)); i++) await sleep(500);
console.log('socket urls', await ev(`JSON.stringify(window.__talkUrls)`));
// The shell's background listener (KeepAliveService) was handed the baked-in door address, which a
// Java bridge object cannot be wrapped to change; hand it the fake's, which replaces it.
console.log('background listener bridge', await ev(`typeof window.HaiKeepAlive?.start`));
await ev(`window.HaiKeepAlive.start('ws://127.0.0.1:${fakePort}/talk')`);
console.log('status', await ev(`document.querySelector('[data-talk-status]')?.textContent`));
console.log('messages at start', await ev(`${thread}?.children.length`));
await shot('android-talk-approval');
console.log('approval card', await ev(`document.querySelector('[data-talk-approval="a1"]')?.textContent`));
await ev(`document.querySelector('[data-talk-approval="a1"] button[aria-label="Approve"]').click()`);
for (let i = 0; i < 20 && (await ev(`!!document.querySelector('[data-talk-approval]')`)); i++) await sleep(250);
console.log('approval frames the socket got', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"approval"')).join('\n'));
console.log('cards left', await ev(`document.querySelectorAll('[data-talk-approval]').length`));
await ev(`(async () => {
  const ta = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'What time is it?');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  document.querySelector('button[aria-label="Send"]').click();
})()`);
for (let i = 0; i < 40 && !(await ev(`${thread}?.textContent.includes('heard you')`)); i++) await sleep(250);
await sleep(500);
console.log('messages after chat', await ev(`${thread}?.children.length`));
console.log('chat frames the socket got', readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"chat"')).length);
await shot('android-talk');
await ev(`document.querySelector('button[aria-label="Talks"]').click()`);
await sleep(500);
console.log('drawer talks', await ev(`document.querySelectorAll('[data-talk-drawer] button').length`));
await shot('android-talk-drawer');
const { execFileSync } = await import('node:child_process');
const answers = () => (execFileSync('adb', ['shell', 'dumpsys', 'notification', '--noredact']).toString().match(/Answer ready/g) || []).length;
// The reply above ended with Talk on screen: no "Answer ready". One asked just before Home ends in
// the background: one, posted by the background listener (run the fake with SLOW of 3 s or more).
console.log('answer notifications after a reply on screen', answers());
await ev(`(async () => {
  const ta = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(ta, 'And tomorrow?');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  document.querySelector('button[aria-label="Send"]').click();
})()`);
execFileSync('adb', ['shell', 'input', 'keyevent', 'KEYCODE_HOME']);
for (let i = 0; i < 60 && answers() === 0; i++) await sleep(500);
console.log('answer notifications after a reply in the background', answers());
// In the background, a new approval: one system notification, posted by the background listener.
execFileSync('adb', ['shell', 'input', 'keyevent', 'KEYCODE_HOME']);
for (let i = 0; i < 40 && (await ev(`document.visibilityState`)) !== 'hidden'; i++) await sleep(250);
console.log('page visibility in background', await ev(`document.visibilityState`));
await fetch(`${fake}/push-approval`);
await sleep(3000);
const posted = execFileSync('adb', ['shell', 'dumpsys', 'notification', '--noredact']).toString();
console.log('notification "Approve web_search?" posted', /Approve web_search\?/.test(posted), /web_search · jarvis/.test(posted));
// The card's buttons, pressed in the shade as the owner would: each must send the page's own
// `approval` frame from the background listener's socket, and the card goes once it is resolved.
// Pressed by accessibility node with shade-press (shade-press/build.sh, installed beforehand): the
// shade's `uiautomator dump` can lag the screen, and a tap at its bounds lands on another app.
const press = async (label) => {
  execFileSync('adb', ['shell', 'cmd', 'statusbar', 'expand-notifications']);
  await sleep(1500);
  let result = 'not on screen';
  // The shade builds only the rows on screen: a slow upward drag scrolls it (a fling or a sideways
  // drag would dismiss a row), then ask again.
  for (let i = 0; i < 8 && result === 'not on screen'; i++) {
    // At the end of the list the same drag closes the shade: reopen it before each try.
    if (i) { execFileSync('adb', ['shell', 'input', 'swipe', '600', '1800', '600', '1200', '800']); await sleep(800); execFileSync('adb', ['shell', 'cmd', 'statusbar', 'expand-notifications']); await sleep(800); }
    const out = execFileSync('adb', ['shell', `am instrument -w -e title 'Approve web_search?' -e label ${label} pronis.shadepress/.Press`]).toString();
    result = out.match(/result=(.*)/)?.[1] ?? out.trim();
  }
  await sleep(2500);
  execFileSync('adb', ['shell', 'cmd', 'statusbar', 'collapse']);
  return result;
};
const approvalFrames = () => readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"type": "approval"') || l.includes('"type":"approval"'));
const pushedId = () => JSON.parse(readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"pushed"')).pop()).pushed;
for (const decision of ['Deny', 'Approve']) {
  if (decision === 'Approve') { await fetch(`${fake}/push-approval`); await sleep(3000); }
  const id = pushedId();
  const before = approvalFrames().length;
  console.log(`${decision} button`, await press(decision));
  console.log(`${decision} sent`, approvalFrames().slice(before));
  const shade = execFileSync('adb', ['shell', 'dumpsys', 'notification', '--noredact']).toString();
  // Live records only: the id stays in dumpsys's history lines ("intercepted: 0|pkg|4208|<id>|…").
  console.log(`card ${id} gone after ${decision}`, !shade.split('\n').some((l) => l.includes('NotificationRecord(') && l.includes(`tag=${id} `)));
}
// BG_WAIT_S: stay in the background that long untouched (no DevTools call: Android may freeze the
// process), then push a second approval. A link that survived posts a second notification.
const bgWait = Number(process.env.BG_WAIT_S || 0);
if (bgWait) {
  const count = (t) => (t.match(/Approve web_search\?/g) || []).length;
  await sleep(bgWait * 1000);
  await fetch(`${fake}/push-approval`);
  await sleep(5000);
  const later = execFileSync('adb', ['shell', 'dumpsys', 'notification', '--noredact']).toString();
  console.log(`after ${bgWait} s in the background:`, readFileSync(chatlog, 'utf8').split('\n').filter((l) => l.includes('"pushed"')).pop());
  console.log('second notification posted', count(later) > count(posted));
}
ws.close();
