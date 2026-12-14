// The owner's phone build reads the cockpit's Talk thread over the door's /talk socket. The frames
// are surface's AG-UI frames, reduced the way cockpit/app.js reduces them; this module is
// reached only from pages/TalkPage.tsx, which only the VITE_OWNER_TALK build imports.

/** Unique to this module: the bundle check greps for it to prove a friend's build carries no Talk code. */
export const TALK_MARK = 'pronis-owner-talk';

export interface TalkTool {
  id: string;
  name: string;
  args: string;
  /** null while the call runs */
  result: string | null;
  /** how much of the reply was written when the call began (surface state.py): the reply is cut there */
  at?: number;
}

export interface TalkMessage {
  id: string;
  role: string;
  content: string;
  tools?: TalkTool[];
  open?: boolean;
  stopped?: boolean;
}

/** A pending approval as the cockpit's card shows it (surface cockpit/approvals.js). */
export interface TalkApproval {
  id: string;
  what: string;
  who?: string;
  /** the call's arguments, clipped */
  detail?: string;
  /** a chat send's text: what is approved, shown whole */
  preview?: string;
  /** the engine's row as surface relayed it, for the dock's approvals list */
  row?: Frame;
}

export interface TalkEntry {
  id: string;
  title: string;
  updated: string;
  count: number;
  /** an @jarvis turn in a chat is still writing this talk (surface gateway.talk_listing) */
  answering?: boolean;
  /** how far that turn is: its tool calls started and answered */
  steps?: number;
}

export interface TalkQuestion {
  id: string;
  label: string;
}

export interface TalkState {
  /** the live thread, shared with the cockpit */
  messages: TalkMessage[];
  /** a talk opened to read while an answer is still being written (talk.list `view`); live frames never touch it */
  view: { id: string; messages: TalkMessage[] } | null;
  replying: boolean;
  talks: TalkEntry[];
  current: string | null;
  approvalsWaiting: number;
  error?: string;
  /** approvals still pending, by their bare id, oldest first */
  pending: TalkApproval[];
  /** Claude Code questions waiting in a cockpit terminal: a label only, never the question (the lock screen shows it) */
  questions: TalkQuestion[];
  /** highest seq handled per thread: a reconnect resends the feed with `replay`, and what was drawn is dropped */
  drawn: Record<string, number>;
  /** the live talk's thread id, from its MESSAGES_SNAPSHOT: other threads are background agents */
  thread?: string;
  /** the phone's own saved copy of a talk, shown until the box answers (talkCopy.ts); null once it has */
  saved: { id: string; at: number; messages: TalkMessage[] } | null;
  /** the talk `messages` belong to; a thread is saved only under the talk it is known to belong to.
   * Frames carry no talk id on a snapshot, so it is learnt from a list (see `custom`, talk.list). */
  owner: string | null;
  /** snapshots since the last list that no list had told the talk of: 0 when a list arrives means its snapshot is still on the way */
  snaps: number;
  /** the talk the next snapshot belongs to, told by a list that arrived ahead of it */
  next: string | null;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Frame = Record<string, any>;

export const initialTalk: TalkState = {
  messages: [], view: null, replying: false, talks: [], current: null,
  approvalsWaiting: 0, pending: [], questions: [], drawn: {}, saved: null, owner: null,
  snaps: 0, next: null,
};

/** What the page draws: the talk being read, else a saved copy until the box answers, else the live thread. */
export const shownMessages = (s: TalkState): TalkMessage[] => s.view?.messages ?? s.saved?.messages ?? s.messages;

/** `wss://host:port/talk` for the build's engine URL (`https://host:port/agent`): same origin, path `/talk`. */
export function talkSocketUrl(apiUrl: string): string {
  const u = new URL(apiUrl);
  return `${u.protocol === 'https:' ? 'wss:' : 'ws:'}//${u.host}/talk`;
}

/** Messages a turn carries as context, as the cockpit's MAX_CHAT (surface cockpit/model.js);
 * a long thread sent whole would also pass the door's 256 KiB frame cap and close the socket. */
export const MAX_CHAT = 40;

/** The only frame that starts a turn: the thread's last lines, then the new one. */
export function chatFrame(messages: readonly TalkMessage[], text: string): Frame {
  const prior = messages.filter((m) => m.content && m.role !== 'note').slice(-MAX_CHAT)
    .map((m) => ({ role: m.role, content: m.content }));
  return { type: 'chat', messages: [...prior, { role: 'user', content: text }] };
}

/** The last question's index: the only one the phone can edit, since surface's
 * `chat.regenerate` replaces the last question; editing an earlier one would drop every answer
 * after it. -1 when nothing was asked. */
export function lastAsked(messages: readonly TalkMessage[]): number {
  for (let i = messages.length - 1; i >= 0; i--) if (messages[i].role === 'user') return i;
  return -1;
}

/** The last question asked again as `text`: surface drops it and its answer, then asks this. */
export function editFrame(messages: readonly TalkMessage[], text: string): Frame {
  return { ...chatFrame(messages.slice(0, Math.max(lastAsked(messages), 0)), text), type: 'chat.regenerate' };
}

const bare = (id: unknown) => String(id ?? '').replace(/^approval-/, '');

const DETAIL_MAX = 400;

/** The card's fields from an approval row, read as cockpit/approvals.js reads them: the
 * engine nests the tool, the agent and the arguments in `payload`. */
export function approvalOf(id: string, value: Frame = {}): TalkApproval {
  const payload = value.payload ?? {};
  const what = payload.tool || value.tool || payload.action || value.action
    || value.capability || value.summary || value.description || 'action';
  const who = payload.agent || value.agent_name || value.agent || value.agent_id;
  const raw = payload.arguments ?? value.arguments ?? value.detail ?? value.reason;
  const detail = raw === undefined ? undefined : (typeof raw === 'string' ? raw : JSON.stringify(raw));
  return {
    id, what: String(what), ...(who ? { who: String(who) } : {}),
    ...(detail ? { detail: detail.length > DETAIL_MAX ? `${detail.slice(0, DETAIL_MAX)}…` : detail } : {}),
    ...(payload.preview ? { preview: String(payload.preview) } : {}),
    ...(Object.keys(value).length ? { row: value } : {}),
  };
}

/** The only frame that stops an @jarvis turn: the id names the talk it is writing; without one
 * the frame stops the cockpit's own live turn. */
export function stopFrame(talk?: string | null): Frame {
  return talk ? { type: 'chat.stop', talk } : { type: 'chat.stop' };
}

/** The talk on screen, when an @jarvis turn is still writing it: it stays read-only, shows its
 * steps, and the Send button is Stop. null otherwise. */
export function answeringView(s: TalkState): string | null {
  const id = s.view?.id;
  return id && s.talks.find((t) => t.id === id)?.answering ? id : null;
}

/** The button reads Stop while the cockpit's own turn or an @jarvis turn on screen is answering. */
export const stopping = (s: TalkState): boolean => s.replying || answeringView(s) !== null;

/** What the Send/Stop button sends: Stop names the @jarvis talk on screen, or none for the live turn;
 * Send only in the live talk, never into one being read. null: nothing to send. */
export function submitFrame(s: TalkState, draft: string, live: boolean): Frame | null {
  if (stopping(s)) return stopFrame(answeringView(s));
  const text = draft.trim();
  if (!text || !live || s.view || s.saved) return null;
  return chatFrame(s.messages, text);
}

/** The talk being read stops being read: the live thread is on screen again, so a saved copy of
 * another talk (opened offline) goes too. */
export function closeView(s: TalkState): TalkState {
  return s.view || s.saved ? { ...s, view: null, saved: null } : s;
}

/** Read as cockpit/talk.js reads: a `view` fixes how far the turn was when the talk was drawn;
 * a later list with more steps asks to open the same talk again, once per change, so each tool call
 * shows as it is made. `viewed` is the steps count last drawn. */
export function reopen(s: TalkState, ev: Frame, viewed: number | null): { viewed: number | null; open: string | null } {
  if (ev?.type !== 'CUSTOM' || ev.name !== 'talk.list' || ev.value?.error) return { viewed, open: null };
  const id = s.view?.id;
  if (!id) return { viewed: null, open: null };
  const steps = s.talks.find((t) => t.id === id)?.steps ?? null;
  if (ev.value?.view) return { viewed: steps, open: null };
  if (answeringView(s) && steps !== viewed) return { viewed: steps, open: id };
  return { viewed, open: null };
}

/** The only frame that deletes a past talk: surface refuses the one on screen and moves the file to the Trash. */
export function deleteFrame(id: string): Frame {
  return { type: 'talk.delete', id };
}

/** One stretch of a reply: the tool calls made at a point, then the text written after them. */
export interface TalkPart {
  tools: TalkTool[];
  content: string;
}

/** A reply cut where its tools ran, as the cockpit's drawThread cuts it: text written before a call
 * stays above it. A tool with no `at` (a talk saved before it existed) goes above the whole text. */
export function partsOf(m: TalkMessage): TalkPart[] {
  const text = m.content;
  const parts: TalkPart[] = [{ tools: [], content: '' }];
  let from = 0;
  for (const t of m.tools ?? []) {
    const at = Math.min(t.at ?? 0, text.length);
    if (at > from) {
      parts[parts.length - 1].content = text.slice(from, at);
      parts.push({ tools: [], content: '' });
      from = at;
    }
    parts[parts.length - 1].tools.push(t);
  }
  parts[parts.length - 1].content = text.slice(from);
  const kept = parts.filter((p) => p.tools.length || p.content);
  return kept.length ? kept : [parts[0]];
}

/** The only frame that answers a card: the one the cockpit sends. Never `always`: surface
 * keeps a phone's answer to this one call anyway. */
export function approvalFrame(id: string, decision: 'approve' | 'deny'): Frame {
  return { type: 'approval', id, decision };
}

/** Approvals not told about yet, as notification lines; their ids join `told`, once per id. */
export function untold(pending: readonly TalkApproval[], told: Set<string>): { title: string; body: string }[] {
  const fresh = pending.filter((a) => !told.has(a.id));
  for (const a of fresh) told.add(a.id);
  return fresh.map((a) => ({ title: 'Approval waiting', body: a.who ? `${a.what} · ${a.who}` : a.what }));
}

/** Questions not told about yet, as notification lines; their ids join `told`, once per id. */
export function untoldQuestions(questions: readonly TalkQuestion[], told: Set<string>): { title: string; body: string }[] {
  const fresh = questions.filter((q) => !told.has(q.id));
  for (const q of fresh) told.add(q.id);
  return fresh.map((q) => ({ title: 'Question waiting', body: q.label }));
}

const questionOf = (v: Frame): TalkQuestion | null =>
  v.id ? { id: String(v.id), label: String(v.label ?? '') } : null;

function withPending(s: TalkState, pending: TalkApproval[]): TalkState {
  return { ...s, pending, approvalsWaiting: pending.length };
}

/** A status change with no row (an ACTIVITY_DELTA) keeps the card it already has. */
function setApproval(s: TalkState, id: string, waiting: boolean, value?: Frame): TalkState {
  const had = s.pending.find((p) => p.id === id);
  const rest = s.pending.filter((p) => p.id !== id);
  if (!waiting) return withPending(s, rest);
  return withPending(s, [...rest, value || !had ? approvalOf(id, value) : had]);
}

/** The reply a tool belongs to: state.py puts a call on the open assistant message. */
function onOpenReply(s: TalkState, change: (m: TalkMessage) => TalkMessage): TalkState {
  for (let i = s.messages.length - 1; i >= 0; i--) {
    const m = s.messages[i];
    if (m.open && m.role !== 'user') {
      const messages = s.messages.slice();
      messages[i] = change(m);
      return { ...s, messages };
    }
  }
  return s;
}

function patchTool(s: TalkState, id: string, change: (t: TalkTool) => TalkTool): TalkState {
  return {
    ...s,
    messages: s.messages.map((m) => (m.tools?.some((t) => t.id === id)
      ? { ...m, tools: m.tools.map((t) => (t.id === id ? change(t) : t)) } : m)),
  };
}

function custom(s: TalkState, ev: Frame): TalkState {
  const value = ev.value ?? {};
  switch (ev.name) {
    case 'refused':
    case 'error':
      return { ...s, saved: null, error: String(value.error ?? ev.name) };
    case 'talk.list': {
      if (value.error) return { ...s, saved: null, error: String(value.error) };
      const talks: TalkEntry[] = Array.isArray(value.talks) ? value.talks : s.talks;
      let view = s.view;
      if (value.view) view = { id: String(value.view.id), messages: value.view.messages ?? [] };
      // The answer ended and the talk read meanwhile became the live one.
      else if (view && value.current === view.id) view = null;
      const current = value.current ?? s.current;
      // The box's list is the truth: a copy of a talk it no longer lists, or a talk it is answering, goes.
      const saved = !value.view && s.saved && talks.some((t) => t.id === s.saved?.id) ? s.saved : null;
      // A reply to talk.open/new is sent straight to the socket, its snapshot through a queue: the
      // list can pass its snapshot. With a snapshot since the last list, its thread is the live
      // talk's; without one, the thread on hand is still the previous talk's until it comes.
      if (value.view) return { ...s, talks, current, view, saved, error: undefined };
      const fresh = s.snaps > 0;
      const owner = fresh ? current : s.owner;
      const next = fresh ? null : (current !== s.current || owner === null ? current : s.next);
      return { ...s, talks, current, view, saved, owner, next, snaps: 0, error: undefined };
    }
    case 'talk.stopped':
      return {
        ...s,
        messages: s.messages.map((m) => (m.id === value.id ? { ...m, stopped: true, open: false } : m)),
      };
    case 'approval.requested':
      return setApproval(s, bare(value.approval_id ?? value.id ?? value.action_id), true, value);
    case 'approval.resolved':
      return setApproval(s, bare(value.approval_id ?? value.id ?? value.action_id), false);
    case 'question.open': {
      const q = questionOf(value);
      // A repeated open for an id (the same session asks again) replaces its entry: one per id.
      if (!q) return s;
      return { ...s, questions: s.questions.some((o) => o.id === q.id) ? s.questions.map((o) => (o.id === q.id ? q : o)) : [...s.questions, q] };
    }
    case 'question.closed':
      return s.questions.some((q) => q.id === value.id) ? { ...s, questions: s.questions.filter((q) => q.id !== value.id) } : s;
    // Sent on every connect and resync: what is not listed was answered while the phone was away.
    case 'question.snapshot':
      return { ...s, questions: (Array.isArray(value.questions) ? value.questions : []).map(questionOf).filter((q: TalkQuestion | null): q is TalkQuestion => !!q) };
    case 'approval.failed':
      return { ...s, error: `The answer did not reach the engine: ${String(value.reason ?? 'unknown')}` };
    default:
      return s;
  }
}

/** One frame in, the next state out. */
export function reduce(prev: TalkState, ev: Frame): TalkState {
  if (!ev || typeof ev !== 'object') return prev;
  let s = prev;
  if (ev.seq != null && ev.type !== 'STATE_SNAPSHOT' && ev.type !== 'MESSAGES_SNAPSHOT') {
    const seen = s.drawn[ev.threadId] ?? 0;
    if (ev.replay && ev.seq <= seen) return prev;
    s = { ...s, drawn: { ...s.drawn, [ev.threadId]: Math.max(seen, ev.seq) } };
  }
  switch (ev.type) {
    case 'STATE_SNAPSHOT': {
      const rows = Object.entries<Frame>(ev.snapshot?.activity ?? {});
      const pending = rows.filter(([, r]) => r.activityType === 'approval' && r.status === 'pending')
        .map(([id, r]) => approvalOf(bare(id), r));
      return { ...withPending(s, pending), replying: !!ev.snapshot?.chat_turn };
    }
    case 'STATE_DELTA': {
      for (const op of ev.delta ?? []) {
        if (op.path === '/chat_turn') s = { ...s, replying: !!op.value, ...(op.value ? { error: undefined } : {}) };
      }
      return s;
    }
    case 'MESSAGES_SNAPSHOT':
      // A note is for the owner's eyes in the cockpit; the phone keeps to the conversation.
      // A talk being read stays: a reconnect or a resync mid-answer resends the live thread, and the
      // switch that ends the reading is told by its own talk.list (current === view.id), as talk.js does.
      return { ...s, saved: null, owner: s.next, next: null, snaps: s.next ? 0 : s.snaps + 1, thread: ev.threadId ?? s.thread, messages: (ev.messages ?? []).filter((m: TalkMessage) => m.role !== 'note') };
    case 'TEXT_MESSAGE_START':
      if (s.messages.some((m) => m.id === ev.messageId)) return s;
      return { ...s, messages: [...s.messages, { id: ev.messageId, role: ev.role ?? 'assistant', content: '', open: true }] };
    case 'TEXT_MESSAGE_CONTENT':
      return { ...s, messages: s.messages.map((m) => (m.id === ev.messageId ? { ...m, content: m.content + (ev.delta ?? '') } : m)) };
    case 'TEXT_MESSAGE_END':
      return { ...s, messages: s.messages.map((m) => (m.id === ev.messageId ? { ...m, open: false } : m)) };
    // A replayed tool event is in the MESSAGES_SNAPSHOT that precedes it already.
    case 'TOOL_CALL_START':
      if (ev.replay) return s;
      return onOpenReply(s, (m) => ({
        ...m,
        tools: [...(m.tools ?? []), { id: ev.toolCallId, name: ev.toolCallName ?? 'tool', args: '', result: null, at: m.content.length }],
      }));
    case 'TOOL_CALL_ARGS':
      return ev.replay ? s : patchTool(s, ev.toolCallId, (t) => ({ ...t, args: t.args + (ev.delta ?? '') }));
    case 'TOOL_CALL_RESULT':
      return ev.replay ? s : patchTool(s, ev.toolCallId, (t) => ({ ...t, result: ev.content ?? '' }));
    case 'RUN_ERROR':
      // Every thread's run frames reach this socket; only the talk's own failed turn is its error.
      if (s.thread && ev.threadId !== s.thread) return s;
      return { ...s, error: String(ev.message ?? 'The run failed') };
    case 'ACTIVITY_SNAPSHOT':
      return ev.activityType === 'approval'
        ? setApproval(s, bare(ev.messageId), ev.content?.status === 'pending', ev.content) : s;
    case 'ACTIVITY_DELTA': {
      if (ev.activityType !== 'approval') return s;
      const status = (ev.patch ?? []).find((p: Frame) => p.path === '/status')?.value;
      return status ? setApproval(s, bare(ev.messageId), status === 'pending') : s;
    }
    case 'CUSTOM':
      return custom(s, ev);
    default:
      return s;
  }
}

export type LinkStatus = 'connecting' | 'live' | 'offline' | 'refused';

export interface TalkLink {
  send(frame: Frame): boolean;
  close(): void;
}

const RETRY_MAX = 10000;
// A link that died without a close (the laptop slept or rebooted) stays open and silent on the
// phone, and the browser hides the server's pings. Quiet for PROBE_MS: ask for the talk list,
// which the cockpit always answers; still quiet at SILENT_MS: give the socket up and reconnect.
const PROBE_MS = 60_000;
const SILENT_MS = 120_000;
// Back on screen, the link gets this long to answer a talk.list before a fresh one replaces it.
const RESUME_MS = 4_000;

/** The socket with a backoff reconnect. 1008 (the door refused this phone) and 1011 (the door
 * could not reach the cockpit) stop it: retrying changes nothing, and the reason is worth reading. */
export function connectTalk(
  url: string,
  onFrame: (frame: Frame) => void,
  onStatus: (status: LinkStatus, reason: string) => void,
): TalkLink {
  let socket: WebSocket | null = null;
  let backoff = 500;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  // Replaces the current socket at once, with no error: the silence was the frozen page's own.
  let renew = () => {};
  // Asks the current socket whether it still answers, and renews it if not.
  let check = () => {};

  const connect = () => {
    onStatus('connecting', '');
    const ws = new WebSocket(url);
    socket = ws;
    let spoke = false;
    let heard = Date.now();
    let ticked = Date.now();
    renew = () => {
      clearInterval(watch);
      clearTimeout(timer);
      ws.onclose = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.close();
      backoff = 500;
      connect();
    };
    check = () => {
      if (ws.readyState !== WebSocket.OPEN) return renew();
      const asked = Date.now();
      ws.send(JSON.stringify({ type: 'talk.list' }));
      setTimeout(() => {
        if (socket === ws && heard < asked) renew();
      }, RESUME_MS);
    };
    const lost = (reason: string) => {
      clearInterval(watch);
      onStatus('offline', reason);
      timer = setTimeout(connect, backoff);
      backoff = Math.min(backoff * 2, RETRY_MAX);
    };
    // Checked every half probe: hidden pages run timers late, so the times are read, not counted.
    const watch = setInterval(() => {
      // A tick this late means the page was frozen (Android, a hidden tab): the quiet is ours.
      const late = Date.now() - ticked > PROBE_MS;
      ticked = Date.now();
      if (ws.readyState !== WebSocket.OPEN) return;
      if (late) return check();
      const quiet = Date.now() - heard;
      if (quiet >= SILENT_MS) {
        ws.onclose = null;
        ws.onmessage = null;
        ws.close();
        lost('No answer from the door');
      } else if (quiet >= PROBE_MS) {
        ws.send(JSON.stringify({ type: 'talk.list' }));
      }
    }, PROBE_MS / 2);
    ws.onopen = () => {
      backoff = 500;
      heard = Date.now();
      onStatus('live', '');
    };
    ws.onmessage = (m) => {
      heard = Date.now();
      let frame: Frame;
      try { frame = JSON.parse(String(m.data)); } catch { return; }
      // Nothing goes out before the server speaks; the list is the first thing the page asks for.
      if (!spoke) {
        spoke = true;
        ws.send(JSON.stringify({ type: 'talk.list' }));
      }
      onFrame(frame);
    };
    ws.onclose = (e) => {
      clearInterval(watch);
      if (stopped) return;
      if (e.code === 1008 || e.code === 1011) {
        onStatus('refused', e.reason || (e.code === 1008 ? 'The door refused this phone' : 'The door could not reach the cockpit'));
        return;
      }
      lost(e.reason || '');
    };
    ws.onerror = () => ws.close();
  };
  connect();
  // Back on screen after Android froze the page: a link that died meanwhile (often with no close)
  // is replaced now, not after the silence limit, and the reconnect's replay brings the answer.
  const onShow = () => {
    if (!document.hidden && !stopped) check();
  };
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onShow);

  return {
    send: (frame) => {
      if (socket?.readyState !== WebSocket.OPEN) return false;
      socket.send(JSON.stringify(frame));
      return true;
    },
    close: () => {
      stopped = true;
      clearTimeout(timer);
      if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onShow);
      socket?.close();
    },
  };
}
