import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TalkApproval } from '../lib/talk';

/** The door's socket: what the lane sent, and a way to answer as the cockpit does. */
class Socket {
  static all: Socket[] = [];
  static OPEN = 1;
  readyState = 1;
  sent: Record<string, unknown>[] = [];
  onopen?: () => void; onclose?: (e: unknown) => void; onmessage?: (e: { data: string }) => void; onerror?: () => void;
  constructor(readonly url: string) { Socket.all.push(this); queueMicrotask(() => this.onopen?.()); }
  send(s: string) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  addEventListener(name: string, fn: () => void) { (this as unknown as Record<string, unknown>)[`on${name}`] = fn; }
  say(type: string, more: object) { this.onmessage?.({ data: JSON.stringify({ type, threadId: 't', seq: 1, timestamp: 1, ...more }) }); }
  chatting(on: boolean) { this.say('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: on }] }); }
  write(id: string, role: string, text: string) {
    this.say('TEXT_MESSAGE_START', { messageId: id, role });
    this.say('TEXT_MESSAGE_CONTENT', { messageId: id, delta: text });
    this.say('TEXT_MESSAGE_END', { messageId: id });
  }
}
const last = <T,>(rows: T[]): T => rows[rows.length - 1];
const tick = () => new Promise((r) => setTimeout(r));
const turn = () => {
  const seen = { text: [] as string[], status: [] as string[], approvals: [] as TalkApproval[][] };
  return { seen, text: (t: string) => void seen.text.push(t), status: (s: string) => void seen.status.push(s), approvals: (a: TalkApproval[]) => void seen.approvals.push(a) };
};

beforeEach(() => {
  Socket.all = [];
  vi.resetModules();
  const kept = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('the owner asks in Talk', () => {
  const open = async (asked = vi.fn()) => {
    vi.stubGlobal('WebSocket', Socket);
    const { ownerLane } = await import('./lanes');
    const lane = ownerLane('https://box.ts.net:8445', asked);
    await tick();
    const ws = Socket.all[0];
    ws.say('STATE_SNAPSHOT', { snapshot: {} });
    ws.say('MESSAGES_SNAPSHOT', { messages: [{ id: 'm1', role: 'user', content: 'before' }, { id: 'm2', role: 'assistant', content: 'an older answer' }] });
    return { lane, ws, asked };
  };

  it('sends the question silent on the computer, and hands back only its own answer', async () => {
    const { lane, ws, asked } = await open();
    const t = turn();
    const done = lane.ask('what now?', t, new AbortController().signal);
    await tick();
    const chat = ws.sent.find((f) => f.type === 'chat')!;
    expect(chat.speak).toBe(false);
    expect(last(chat.messages as { content: string }[])!.content).toBe('what now?');
    expect(asked).toHaveBeenCalledOnce();
    ws.chatting(true);
    ws.write('u3', 'user', 'what now?');
    ws.write('a4', 'assistant', 'Lunch.');
    ws.chatting(false);
    await done;
    expect(last(t.seen.text)).toBe('Lunch.');
    expect(t.seen.text.join()).not.toContain('older');
  });

  it('an abort stops the answer on the computer', async () => {
    const { lane, ws } = await open();
    const stop = new AbortController();
    const done = lane.ask('long one', turn(), stop.signal);
    await tick();
    ws.chatting(true);
    stop.abort();
    await expect(done).rejects.toMatchObject({ name: 'AbortError' });
    expect(last(ws.sent)!.type).toBe('chat.stop');
  });

  it('an abort before the computer began stops it too', async () => {
    const { lane, ws } = await open();
    const stop = new AbortController();
    const done = lane.ask('long one', turn(), stop.signal);
    await tick();
    stop.abort();
    await expect(done).rejects.toMatchObject({ name: 'AbortError' });
    expect(ws.sent.map((f) => f.type).slice(-2)).toEqual(['chat', 'chat.stop']);
  });
});

it('a door that gives no answer is said, not taken for a guest', async () => {
  vi.resetModules();
  vi.doMock('../lib/ownerGate', () => ({ refreshOwner: async () => null, isOwner: () => false, ownerBase: () => undefined }));
  const { openLane } = await import('./lanes');
  await expect(openLane()).rejects.toThrow('does not answer');
  vi.doUnmock('../lib/ownerGate');
});

describe('a guest asks as the app chats', () => {
  const sse = (...events: string[]) => new Response(events.map((e) => `${e}\n\n`).join(''), { headers: { 'content-type': 'text/event-stream' } });
  const open = async (answer: () => Response) => {
    vi.stubGlobal('fetch', vi.fn(async (url: RequestInfo | URL) => {
      if (String(url).endsWith('/v1/models')) return Response.json({ data: [{ id: 'm', object: 'model' }] });
      if (String(url).endsWith('/v1/chat/completions')) return answer();
      return Response.json({ actions: [] });
    }));
    const { guestLane } = await import('./lanes');
    const { useAppStore } = await import('../lib/store');
    return { lane: guestLane(), store: useAppStore };
  };

  it('keeps the talk among the chats, follow-up included', async () => {
    const { lane, store } = await open(() => sse('data: {"choices":[{"delta":{"content":"Hel"}}]}', 'data: {"choices":[{"delta":{"content":"lo."}}]}', 'data: [DONE]'));
    expect(lane.page()).toBeNull();
    const t = turn();
    await lane.ask('hi', t, new AbortController().signal);
    expect(last(t.seen.text)).toBe('Hello.');
    await lane.ask('and now?', turn(), new AbortController().signal);
    const chats = store.getState().conversations;
    expect(chats).toHaveLength(1);
    expect(lane.page()).toBe(`/chat/${chats[0].id}`);
    expect(JSON.parse(localStorage.getItem('openjarvis-conversations')!).conversations[chats[0].id].messages.map((m: { content: string }) => m.content))
      .toEqual(['hi', 'Hello.', 'and now?', 'Hello.']);
  });

  it('a follow-up the app sends before the answer ends comes after it', async () => {
    let end = () => {};
    const { lane, store } = await open(() => new Response(new ReadableStream({
      start(c) { end = () => { c.enqueue(new TextEncoder().encode('data: {"choices":[{"delta":{"content":"First."}}]}\n\ndata: [DONE]\n\n')); c.close(); }; },
    }), { headers: { 'content-type': 'text/event-stream' } }));
    const done = lane.ask('one', turn(), new AbortController().signal);
    await vi.waitFor(() => expect(store.getState().conversations[0]?.messages).toHaveLength(2));
    const { id } = store.getState().conversations[0];
    store.getState().addMessage(id, { id: 'q2', role: 'user', content: 'two', timestamp: 2 });
    store.getState().addMessage(id, { id: 'a2', role: 'assistant', content: 'Second.', timestamp: 2 });
    await tick();
    end();
    await done;
    expect(store.getState().messages.map((m) => m.content)).toEqual(['one', 'First.', 'two', 'Second.']);
    expect(store.getState().messages[1].answering).toBeUndefined();
  });

  it('an answer that never came is said, and marked cut short in the chat', async () => {
    const { lane, store } = await open(() => sse('data: [DONE]'));
    await expect(lane.ask('hi', turn(), new AbortController().signal)).rejects.toThrow('No answer came back');
    expect(last(store.getState().conversations[0].messages)).toMatchObject({ role: 'assistant', interrupted: true });
  });
});
