// Headless check of the staff chat's approval card (taint ask during a chat).
//
//   DIST=<built frontend> CHROME=<chrome-headless-shell> node check-approval-card.cjs
//
// A stub engine serves the built app and answers a chat request by streaming one
// token, then holding the stream until /v1/approvals/<id>/approve or /deny is
// called, exactly as the real engine holds a run on a pending approval. The
// dock starts collapsed on its "now" tab: the card must still appear, with the
// prompt text and target, and the button must reach the engine.
// Headless only, throwaway profile, killed in the same process.
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { spawn } = require('node:child_process');

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };
const freePort = () => new Promise((res) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PROMPT = "Allow execution of tool 'gdocs_append' with args {'doc_id': 'doc-42', 'text': 'quarterly figures'}? [target: Doc 'Budget' is shared with 3 people]";
const json = (resp, body, code = 200) => { resp.writeHead(code, { 'content-type': 'application/json' }); resp.end(JSON.stringify(body)); };

function stubEngine(dist, port) {
  const state = { calls: [], decided: null, chatResp: null };
  const srv = http.createServer((req, resp) => {
    const url = new URL(req.url, 'http://x');
    const key = `${req.method} ${url.pathname}`;
    if (key === 'GET /health') return json(resp, { status: 'ok' });
    if (key === 'GET /v1/models') return json(resp, { object: 'list', data: [{ id: 'stub-model', object: 'model', created: 0, owned_by: 'check' }] });
    if (key === 'POST /v1/chat/completions') {
      req.resume();
      resp.writeHead(200, { 'content-type': 'text/event-stream' });
      resp.write(`data: ${JSON.stringify({ choices: [{ delta: { content: 'Adding it to the Doc. ' } }] })}\n\n`);
      state.chatResp = resp;
      return;
    }
    if (key === 'GET /v1/approvals/pending') {
      const open = state.chatResp && !state.decided;
      return json(resp, { count: open ? 1 : 0, actions: open ? [{ id: 'act-1', action_type: 'tool_call', description: PROMPT, payload: { tool: 'gdocs_append', arguments: "{'doc_id': 'doc-42'}", taint: '' }, permission_key: 'tool_call:gdocs_append#taint', tier: 'high', status: 'pending', created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 600000).toISOString() }] : [] });
    }
    const m = key.match(/^POST \/v1\/approvals\/act-1\/(approve|deny)$/);
    if (m) {
      state.calls.push(m[1]);
      state.decided = m[1];
      const ok = m[1] === 'approve';
      state.chatResp.write(`data: ${JSON.stringify({ choices: [{ delta: { content: ok ? 'Done: the text was added.' : 'Refused: you declined the edit.' } }] })}\n\n`);
      state.chatResp.write(`data: ${JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] })}\n\ndata: [DONE]\n\n`);
      state.chatResp.end();
      return json(resp, { status: ok ? 'approved' : 'denied', id: 'act-1' });
    }
    if (/^\/(v1|health|api)(\/|$)/.test(url.pathname)) { resp.writeHead(503); resp.end(); return; }
    let file = path.join(dist, url.pathname);
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist, 'index.html');
    resp.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream' });
    fs.createReadStream(file).pipe(resp);
  });
  return new Promise((res) => srv.listen(port, '127.0.0.1', () => res({ srv, state })));
}

class Cdp {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); this.events = []; ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id) { const p = this.pending.get(msg.id); this.pending.delete(msg.id); msg.error ? p.reject(new Error(msg.error.message)) : p.resolve(msg.result); } else this.events.push(msg); }; }
  send(method, params = {}) { const id = ++this.id; this.ws.send(JSON.stringify({ id, method, params })); return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject })); }
  async eval(expression) { const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text); return r.result.value; }
  async goto(url) { this.events = []; await this.send('Page.navigate', { url }); for (let i = 0; i < 100; i++) { if (this.events.some((e) => e.method === 'Page.loadEventFired')) break; await sleep(100); } await sleep(2000); }
  async until(expression, ms = 8000) { for (let t = 0; t < ms; t += 200) { if (await this.eval(expression)) return true; await sleep(200); } return false; }
}

async function scenario(button, expectText) {
  const [port, cdpPort] = [await freePort(), await freePort()];
  const { srv, state } = await stubEngine(process.env.DIST, port);
  const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || '/tmp', 'oj-chrome-'));
  const chrome = spawn('setpriv', ['--pdeathsig', 'KILL', '--', process.env.CHROME,
    '--headless=old', '--no-sandbox', '--disable-crash-reporter', '--ozone-platform=headless',
    '--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--in-process-gpu', '--hide-scrollbars',
    '--window-size=1280,900', `--user-data-dir=${profile}`, `--remote-debugging-port=${cdpPort}`, 'about:blank',
  ], { stdio: 'ignore' });
  const fails = [];
  try {
    let targets = [];
    for (let i = 0; i < 100 && !targets.length; i++) {
      await sleep(200);
      try { targets = (await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json()).filter((t) => t.type === 'page'); } catch {}
    }
    if (!targets.length) return ['chrome never exposed a page target'];
    const ws = new WebSocket(targets[0].webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    const cdp = new Cdp(ws);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    // Dock collapsed, on the tab that is not the approvals one.
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: `localStorage.setItem('openjarvis-dock', JSON.stringify({ open: false, tab: 'now' }));` });
    await cdp.goto(`http://127.0.0.1:${port}/`);
    await cdp.eval(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'No Thanks')?.click()`);
    await sleep(300);
    if ((await cdp.eval(`document.querySelector('[data-dock]')?.getAttribute('data-open')`)) !== 'false') fails.push('dock did not start collapsed');

    await cdp.eval(`document.querySelector('textarea').focus()`);
    await cdp.send('Input.insertText', { text: 'Add the figures to the Budget doc' });
    for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', { type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: type === 'keyDown' ? '\r' : undefined });

    if (!(await cdp.until(`!!document.querySelector('[data-approval="act-1"]')`))) { fails.push('no approval card appeared during the chat'); return fails; }
    const dock = await cdp.eval(`document.querySelector('[data-dock]').getAttribute('data-open')`);
    if (dock !== 'true') fails.push(`dock not opened by the pending approval (data-open=${dock})`);
    const text = await cdp.eval(`document.querySelector('[data-approval="act-1"]').textContent`);
    for (const needle of ["gdocs_append", "'text': 'quarterly figures'", "[target: Doc 'Budget' is shared with 3 people]"]) {
      if (!text.includes(needle)) fails.push(`card text lacks ${needle}: ${JSON.stringify(text)}`);
    }
    if (state.calls.length) fails.push('engine was called before any click');
    const label = button === 'approve' ? 'Approve' : 'Deny';
    await cdp.eval(`[...document.querySelectorAll('[data-approval="act-1"] button')].find((b) => b.textContent.trim() === '${label}').click()`);
    if (!(await cdp.until(`document.body.textContent.includes(${JSON.stringify(expectText)})`))) fails.push(`chat never showed ${JSON.stringify(expectText)}`);
    if (JSON.stringify(state.calls) !== JSON.stringify([button])) fails.push(`engine calls ${JSON.stringify(state.calls)}, wanted ["${button}"]`);
    if (!(await cdp.until(`!document.querySelector('[data-approval="act-1"]')`))) fails.push('card still shown after the decision');
  } finally {
    const exited = new Promise((res) => chrome.once('exit', res));
    chrome.kill('SIGKILL');
    await exited;
    srv.closeAllConnections();
    srv.close();
    // Chrome's helper processes can still be writing; a leftover temp profile is harmless.
    try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch {}
  }
  return fails;
}

(async () => {
  let bad = 0;
  for (const [button, expectText] of [['approve', 'Done: the text was added.'], ['deny', 'Refused: you declined the edit.']]) {
    const fails = await scenario(button, expectText);
    console.log(`${fails.length ? 'FAIL' : 'ok'}: ${button}${fails.length ? ' ' + fails.join('; ') : ''}`);
    bad += fails.length;
  }
  console.log(bad ? 'approval card check: FAIL' : 'approval card check: ok (approve and deny)');
  process.exit(bad ? 1 : 0);
})();
