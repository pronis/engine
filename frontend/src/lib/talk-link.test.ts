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
});
