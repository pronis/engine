import { afterEach, describe, expect, it, vi } from 'vitest';
import { beginLink, doorToken, linkPending, savedDoor } from './door';
import { resumeLinkFromLaunch } from './doorLink';

const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
});

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
  store.clear();
  vi.unstubAllEnvs();
});

const SITE = 'https://friend.example';

// A phone that killed the app while the person signed in in the browser: a fresh process, the verifier only in storage.
describe('a cold start from the return link', () => {
  const start = async () => {
    let opened = '';
    await beginLink(SITE, async (u) => { opened = u; });
    return new URL(opened).searchParams.get('state') ?? '';
  };

  it('finishes the sign-in from the launch URL with no screen waiting', async () => {
    const state = await start();
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ token: 'pdt_cold', login: 'a@b.c' }), { status: 200 })) as unknown as typeof fetch;
    const back = await resumeLinkFromLaunch(async () => [`pronis://link?code=pdc_1&state=${state}`]);
    expect(back).toEqual({ site: SITE });
    expect(doorToken()).toBe('pdt_cold');
    expect(savedDoor()).toBe(SITE);
    expect(linkPending()).toBe(false);
  });

  it('reports a refusal, and does nothing for an ordinary launch or a forged return', async () => {
    const state = await start();
    expect(await resumeLinkFromLaunch(async () => null)).toBeNull();
    expect(await resumeLinkFromLaunch(async () => [`pronis://link?code=c&state=forged`])).toBeNull();
    expect(linkPending()).toBe(true);
    const back = await resumeLinkFromLaunch(async () => [`pronis://link?error=access_denied&state=${state}`]);
    expect(back).toEqual({ error: expect.stringContaining('cancelled') });
    expect(doorToken()).toBe('');
  });

  it('is quiet when the deep-link plugin is missing', async () => {
    expect(await resumeLinkFromLaunch(async () => { throw new Error('no plugin'); })).toBeNull();
  });
});
