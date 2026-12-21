// The app shows Talk and owner approvals only when the door says the caller owns the box. Every
// other answer (a guest, an older door without /owner, a refusal, a timeout, garbage) is "not owner".
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const DOOR = 'https://door.example';
let engine = `${DOOR}/agent`;
let tauri = false;
let guestDoor: string | null = null;
const startTalk = vi.fn();
const stopTalk = vi.fn();
vi.mock('./door', () => ({ engineUrl: () => engine }));
vi.mock('./api', () => ({ isTauri: () => tauri }));
vi.mock('./talkLive', () => ({ startTalk, stopTalk }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: async () => guestDoor }));

const answer = (body: unknown, status = 200) => vi.fn(async () => new Response(typeof body === 'string' ? body : JSON.stringify(body), { status }));

async function gate() {
  return import('./ownerGate');
}

describe('ownerGate', () => {
  beforeEach(() => {
    vi.resetModules();
    startTalk.mockClear();
    stopTalk.mockClear();
    engine = `${DOOR}/agent`;
    tauri = false;
    guestDoor = null;
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
  });
  afterEach(() => vi.unstubAllEnvs());

  it('says owner only for a 200 with owner true', async () => {
    const { askDoor } = await gate();
    expect(await askDoor(DOOR, answer({ owner: true }) as never)).toBe(true);
  });

  it.each([
    ['a guest', answer({ owner: false })],
    ['an older door (404)', answer({ error: 'not found' }, 404)],
    ['a refusal', answer({ error: 'x' }, 403)],
    ['the string "true"', answer({ owner: 'true' })],
    ['an empty object', answer({})],
    ['null', answer('null')],
    ['not JSON', answer('<html>')],
  ])('says not owner for %s', async (_name, get) => {
    const { askDoor } = await gate();
    expect(await askDoor(DOOR, get as never)).toBe(false);
  });

  it.each([
    ['a network error', vi.fn(async () => { throw new TypeError('offline'); })],
    ['a 502 from a door that is starting', answer({ error: 'x' }, 502)],
  ])('has no answer for %s', async (_name, get) => {
    const { askDoor } = await gate();
    expect(await askDoor(DOOR, get as never)).toBeNull();
  });

  it('asks the door at /owner, uncached, with a timeout', async () => {
    const { askDoor } = await gate();
    const get = answer({ owner: true });
    await askDoor(DOOR, get as never);
    const [url, init] = get.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${DOOR}/owner`);
    expect(init.cache).toBe('no-store');
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });

  it('turns the owner view on for a phone whose door says so, and back off when it later says no', async () => {
    const g = await gate();
    expect(g.isOwner()).toBe(false);
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.isOwner()).toBe(true);
    expect(g.ownerBase()).toBe(`${DOOR}/agent`);
    await g.refreshOwner(answer({ owner: false }) as never);
    expect(g.isOwner()).toBe(false);
    expect(g.ownerBase()).toBeUndefined();
  });

  it('an older door answering 404 leaves a phone not owner', async () => {
    const g = await gate();
    await g.refreshOwner(answer({ error: 'not found' }, 404) as never);
    expect(g.isOwner()).toBe(false);
  });

  it('a check the door never answered keeps an owner an owner (a phone resuming offline)', async () => {
    const g = await gate();
    await g.refreshOwner(answer({ owner: true }) as never);
    await g.refreshOwner(vi.fn(async () => { throw new TypeError('offline'); }) as never);
    expect(g.isOwner()).toBe(true);
    await g.refreshOwner(answer({ owner: false }) as never);
    expect(g.isOwner()).toBe(false);
  });

  it('a phone that was never told yes stays not owner when the door does not answer', async () => {
    const g = await gate();
    await g.refreshOwner(vi.fn(async () => { throw new TypeError('offline'); }) as never);
    expect(g.isOwner()).toBe(false);
  });

  it('a slow older answer never overrides a newer one', async () => {
    const g = await gate();
    let release: (r: Response) => void = () => {};
    const slow = vi.fn(() => new Promise<Response>((r) => { release = r; }));
    const first = g.refreshOwner(slow as never);
    await Promise.resolve();
    await Promise.resolve();
    await g.refreshOwner(answer({ owner: false }) as never);
    release(new Response(JSON.stringify({ owner: true })));
    await first;
    expect(g.isOwner()).toBe(false);
  });

  it('the owner build flag is owner without asking', async () => {
    vi.stubEnv('VITE_OWNER_TALK', '1');
    const g = await gate();
    const get = answer({ owner: false });
    expect(g.isOwner()).toBe(true);
    expect(await g.refreshOwner(get as never)).toBe(true);
    expect(get).not.toHaveBeenCalled();
    expect(g.ownerBase()).toBeUndefined();
  });

  it('asks nothing and is not owner when the app has no door (web build, local model, own key)', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', '');
    tauri = true;
    guestDoor = null;
    const g = await gate();
    const get = answer({ owner: true });
    await g.refreshOwner(get as never);
    expect(get).not.toHaveBeenCalled();
    expect(g.isOwner()).toBe(false);
  });

  it('a desktop app on a friend door asks the door the shell names', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', '');
    tauri = true;
    guestDoor = DOOR;
    const g = await gate();
    const get = answer({ owner: true });
    await g.refreshOwner(get as never);
    expect((get.mock.calls[0] as unknown[])[0]).toBe(`${DOOR}/owner`);
    expect(g.isOwner()).toBe(true);
  });

  it('a phone with no door entered yet asks nothing', async () => {
    engine = '';
    const g = await gate();
    const get = answer({ owner: true });
    await g.refreshOwner(get as never);
    expect(get).not.toHaveBeenCalled();
    expect(g.isOwner()).toBe(false);
  });
});

describe('followOwner: Talk does not start for a non-owner', () => {
  beforeEach(() => {
    vi.resetModules();
    startTalk.mockClear();
    stopTalk.mockClear();
  });

  it('never imports or starts Talk for a non-owner', async () => {
    const { followOwner } = await gate();
    await followOwner(false);
    expect(startTalk).not.toHaveBeenCalled();
    expect(stopTalk).not.toHaveBeenCalled();
  });

  it('starts Talk for an owner, and stops it when the door later says no', async () => {
    const { followOwner } = await gate();
    await followOwner(true);
    expect(startTalk).toHaveBeenCalledTimes(1);
    await followOwner(false);
    expect(stopTalk).toHaveBeenCalledTimes(1);
  });
});
