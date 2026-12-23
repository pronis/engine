import { afterEach, describe, expect, it, vi } from 'vitest';
import { desktopDoorToken, forgetDesktopDoorToken } from './door';
import { fetchOwner } from './reviews';
import { fetchQueue } from './queue';
import { askDoor } from './ownerGate';

// A guest build baked for friend X, then "change source" and a sign-in to website A: A's token must never reach X.
const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
});

const A = 'https://a.example';
const X = 'https://x.example';
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
  forgetDesktopDoorToken();
  store.clear();
});

const reply = () => vi.fn(async (_url?: unknown, _init?: RequestInit) => new Response(JSON.stringify({ busy: false, owner: false }), { status: 200 }));
const sent = (f: ReturnType<typeof reply>) => (f.mock.calls[0][1] as RequestInit).headers as Record<string, string>;

describe('the desktop door token on calls from the webview', () => {
  const load = async () => { await desktopDoorToken(async () => [A, 'pdt_A']); };

  it('reviews, queue and the owner check carry no Authorization to a baked door that is not the token\'s site', async () => {
    await load();
    const f = reply();
    globalThis.fetch = f as unknown as typeof fetch;
    await fetchOwner(X);
    expect(sent(f)).toEqual({});
    f.mockClear();
    await fetchQueue(X, 'm');
    expect(sent(f)).toEqual({});
    const get = reply();
    await askDoor(X, get as unknown as typeof fetch);
    expect(sent(get)).toEqual({});
  });

  it('the same calls carry it to the site it was made for', async () => {
    await load();
    const f = reply();
    globalThis.fetch = f as unknown as typeof fetch;
    await fetchQueue(A, 'm');
    expect(sent(f)).toEqual({ Authorization: 'Bearer pdt_A' });
  });
});
