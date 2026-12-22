import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { guardSession } from './session-expiry';

const mem = new Map<string, string>();
vi.stubGlobal('sessionStorage', {
  getItem: (k: string) => mem.get(k) ?? null,
  setItem: (k: string, v: string) => void mem.set(k, v),
});
vi.stubGlobal('window', { location: { origin: 'https://cocobrain.eu', href: 'https://cocobrain.eu/chat?x=1', pathname: '/chat', search: '?x=1' } });

const html = (status: number) => new Response('<html>Sign in</html>', { status, headers: { 'content-type': 'text/html' } });
const json = (status: number) => new Response('{"error":{"code":"not_a_guest"}}', { status, headers: { 'content-type': 'application/json' } });

let go: Mock<(url: string) => void>;
let t = 1_000_000;
const make = (res: Response, web = true) => {
  go = vi.fn<(url: string) => void>();
  return guardSession(async () => res, { web: () => web, lang: () => 'en', now: () => t, go });
};
const door = 'https://cocobrain.eu/agent/v1/chat/completions';

beforeEach(() => {
  mem.clear();
  t += 10 * 60_000;
});

describe('guardSession', () => {
  it('sends the page to sign in when the website door answers an HTML 403', async () => {
    const f = make(html(403));
    const raced = await Promise.race([f(door), new Promise((r) => setTimeout(() => r('pending'), 20))]);
    expect(raced).toBe('pending');
    expect(go).toHaveBeenCalledWith('/oauth2/start?rd=%2Fchat%3Fx%3D1');
  });
  it('does the same for an HTML 401 on the reviews and queue paths', async () => {
    for (const path of ['/reviews', '/queue?model=a']) {
      mem.clear();
      const f = make(html(401));
      void f(`https://cocobrain.eu${path}`);
      await new Promise((r) => setTimeout(r, 5));
      expect(go).toHaveBeenCalledTimes(1);
    }
  });
  it('leaves the door\'s own JSON refusal to the usual message', async () => {
    const res = json(403);
    const f = make(res);
    expect(await f(door)).toBe(res);
    expect(go).not.toHaveBeenCalled();
  });
  it('says the sign-in ended instead of looping within a minute', async () => {
    const f = make(html(403));
    void f(door);
    await new Promise((r) => setTimeout(r, 5));
    expect(go).toHaveBeenCalledTimes(1);
    t += 30_000;
    await expect(f(door)).rejects.toThrow('Your sign-in ended. Reload the page to sign in again.');
    expect(go).toHaveBeenCalledTimes(1);
  });
  it('redirects again once the stamp is older than a minute', async () => {
    const f = make(html(403));
    void f(door);
    await new Promise((r) => setTimeout(r, 5));
    t += 61_000;
    void f(door);
    await new Promise((r) => setTimeout(r, 5));
    expect(go).toHaveBeenCalledTimes(2);
  });
  it('changes nothing on the phone and desktop builds', async () => {
    const res = html(403);
    const f = make(res, false);
    expect(await f(door)).toBe(res);
    expect(go).not.toHaveBeenCalled();
  });
  it('ignores other origins and paths', async () => {
    for (const u of ['https://other.example/agent/x', 'https://cocobrain.eu/somewhere']) {
      const res = html(403);
      const f = make(res);
      expect(await f(u)).toBe(res);
    }
  });
});
