import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { healthState } from './api';
import { SIGNED_OUT_EVENT } from './door';
import { streamChat, streamResearch } from './sse';

// A phone signed in to site A: every call under A carries the token (a site routes only a bearer to the door), a baked door X never gets it.
const store = new Map<string, string>();
const A = 'https://a.example';
const X = 'https://x.example';

beforeEach(() => {
  store.clear();
  store.set('pronis-door', A);
  store.set('pronis-door-token', 'pdt_A');
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  });
  vi.stubEnv('VITE_REMOTE_AGENT', '1');
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const sentAuth = (f: ReturnType<typeof vi.fn>) => ((f.mock.calls[0][1] as RequestInit).headers as Record<string, string> | undefined)?.Authorization;
const ok = () => vi.fn(async (_u?: unknown, _i?: RequestInit) => new Response('data: [DONE]\n\n', { status: 200 }));
const drain = async (g: AsyncGenerator<unknown>) => { for await (const _ of g) { /* drain */ } };

describe('a phone signed in to a friend\'s website', () => {
  it('health carries the token to the door', async () => {
    const f = ok();
    vi.stubGlobal('fetch', f);
    expect(await healthState()).toBe('ok');
    expect(f.mock.calls[0][0]).toBe(`${A}/agent/health`);
    expect(sentAuth(f)).toBe('Bearer pdt_A');
  });

  it('health to a baked door X carries none', async () => {
    vi.stubEnv('VITE_API_URL', X);
    const f = ok();
    vi.stubGlobal('fetch', f);
    await healthState();
    expect(f.mock.calls[0][0]).toBe(`${X}/health`);
    expect(sentAuth(f)).toBeUndefined();
  });

  it('chat and research carry the token to the door, and none to X', async () => {
    let f = ok();
    vi.stubGlobal('fetch', f);
    await drain(streamChat({ model: 'm', messages: [] } as never));
    expect(sentAuth(f)).toBe('Bearer pdt_A');
    f = ok();
    vi.stubGlobal('fetch', f);
    await drain(streamResearch('q')).catch(() => {});
    expect(sentAuth(f)).toBe('Bearer pdt_A');
    vi.stubEnv('VITE_API_URL', X);
    f = ok();
    vi.stubGlobal('fetch', f);
    await drain(streamChat({ model: 'm', messages: [] } as never));
    expect(sentAuth(f)).toBeUndefined();
  });

  it('a chat answered 401 signed_out clears the token and tells the app', async () => {
    const heard = vi.fn();
    vi.stubGlobal('window', { dispatchEvent: heard, location: { href: 'http://localhost/' } });
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ error: { type: 'signed_out', message: 'gone' } }), { status: 401 })));
    await expect(drain(streamChat({ model: 'm', messages: [] } as never))).rejects.toBeTruthy();
    expect(store.has('pronis-door-token')).toBe(false);
    expect((heard.mock.calls[0][0] as Event).type).toBe(SIGNED_OUT_EVENT);
  });
});
