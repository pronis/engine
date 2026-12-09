// connectTalk notices a link that died without a close: a laptop that slept or rebooted sends no
// FIN, so the phone's socket stays open and "Live" while nothing arrives (2026-11-14).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectTalk } from './talk';

class FakeSocket {
  static all: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(s: string) { this.sent.push(s); }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  say(frame: object) { this.onmessage?.({ data: JSON.stringify(frame) }); }
}

describe('connectTalk liveness', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.all = [];
    vi.stubGlobal('WebSocket', FakeSocket);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('asks for an answer after a quiet minute and reconnects when none comes', () => {
    const statuses: string[] = [];
    const link = connectTalk('wss://door/talk', () => {}, (s) => statuses.push(s));
    const first = FakeSocket.all[0];
    first.open();
    first.say({ type: 'STATE_SNAPSHOT' });
    expect(first.sent).toEqual(['{"type":"talk.list"}']);
    vi.advanceTimersByTime(30_000);
    expect(first.sent).toHaveLength(1); // a socket that spoke recently is left alone
    vi.advanceTimersByTime(45_000);
    expect(first.sent[first.sent.length - 1]).toBe('{"type":"talk.list"}'); // the probe
    expect(first.sent.length).toBeGreaterThan(1);
    vi.advanceTimersByTime(60_000);
    expect(first.readyState).toBe(3); // given up on
    expect(statuses).toContain('offline');
    vi.advanceTimersByTime(1_000);
    expect(FakeSocket.all).toHaveLength(2); // and a new one opened
    link.close();
  });

  it('keeps a socket that answers the probe', () => {
    const link = connectTalk('wss://door/talk', () => {}, () => {});
    const s = FakeSocket.all[0];
    s.open();
    s.say({ type: 'STATE_SNAPSHOT' });
    for (let i = 0; i < 10; i++) {
      vi.advanceTimersByTime(60_000);
      s.say({ type: 'CUSTOM', name: 'talk.list' });
    }
    expect(s.readyState).toBe(1);
    expect(FakeSocket.all).toHaveLength(1);
    link.close();
  });

  // Android freezes a hidden page; its socket may die meanwhile with no reset (the phone changed
  // network) while the answer finishes on the box. Coming back must fetch it, not draw an error.
  describe('coming back after a freeze', () => {
    let page: EventTarget & { hidden: boolean };
    const show = () => { page.hidden = false; page.dispatchEvent(new Event('visibilitychange')); };
    beforeEach(() => {
      page = Object.assign(new EventTarget(), { hidden: true });
      vi.stubGlobal('document', page);
    });

    it('reconnects at once when the old link stays silent, with no error', () => {
      const statuses: [string, string][] = [];
      const frames: object[] = [];
      const link = connectTalk('wss://door/talk', (f) => frames.push(f), (s, r) => statuses.push([s, r]));
      const first = FakeSocket.all[0];
      first.open();
      first.say({ type: 'STATE_SNAPSHOT' });
      statuses.length = 0;
      vi.setSystemTime(Date.now() + 150_000); // frozen: no timer ran
      show();
      expect(first.sent[first.sent.length - 1]).toBe('{"type":"talk.list"}'); // is it still there?
      vi.advanceTimersByTime(5_000);
      expect(first.readyState).toBe(3);
      expect(FakeSocket.all).toHaveLength(2);
      const second = FakeSocket.all[1];
      second.open();
      second.say({ type: 'MESSAGES_SNAPSHOT', messages: [{ id: 'a', role: 'assistant', content: 'the answer' }] });
      expect(frames[frames.length - 1]).toMatchObject({ type: 'MESSAGES_SNAPSHOT' });
      expect(statuses).toEqual([['connecting', ''], ['live', '']]);
      link.close();
    });

    it('keeps a link that answers when the page comes back', () => {
      const link = connectTalk('wss://door/talk', () => {}, () => {});
      const s = FakeSocket.all[0];
      s.open();
      s.say({ type: 'STATE_SNAPSHOT' });
      show();
      s.say({ type: 'CUSTOM', name: 'talk.list' });
      vi.advanceTimersByTime(10_000);
      expect(s.readyState).toBe(1);
      expect(FakeSocket.all).toHaveLength(1);
      link.close();
    });

    it('reconnects at once when the link closed while hidden', () => {
      const link = connectTalk('wss://door/talk', () => {}, () => {});
      const s = FakeSocket.all[0];
      s.open();
      for (let i = 0; i < 4; i++) { // a few failed retries while hidden: the backoff grew
        FakeSocket.all[FakeSocket.all.length - 1].onclose?.({ code: 1006, reason: '' });
        vi.advanceTimersByTime(500 * 2 ** i);
      }
      const n = FakeSocket.all.length;
      FakeSocket.all[n - 1].onclose?.({ code: 1006, reason: '' });
      show();
      expect(FakeSocket.all).toHaveLength(n + 1); // no wait for the 8 s backoff
      link.close();
    });

    it('does not call the door silent for the time the page was frozen', () => {
      const statuses: [string, string][] = [];
      const link = connectTalk('wss://door/talk', () => {}, (s, r) => statuses.push([s, r]));
      const first = FakeSocket.all[0];
      first.open();
      first.say({ type: 'STATE_SNAPSHOT' });
      vi.setSystemTime(Date.now() + 150_000);
      vi.advanceTimersByTime(30_000); // the late timer runs before the page is shown
      vi.advanceTimersByTime(5_000); // and the old link does not answer its talk.list
      expect(statuses.some(([, r]) => r === 'No answer from the door')).toBe(false);
      expect(statuses.map(([s]) => s)).not.toContain('offline');
      expect(FakeSocket.all).toHaveLength(2); // a quiet fresh link instead
      link.close();
    });
  });
});
