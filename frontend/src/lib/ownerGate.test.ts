// The app shows Talk and owner approvals only when the door says the caller owns the box. Every
// other answer (a guest, an older door without /owner, a refusal, a timeout, garbage) is "not owner".
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const DOOR = 'https://door.example';
let engine = `${DOOR}/agent`;
let tauri = false;
let guestDoor: string | null = null;
const startTalk = vi.fn();
const stopTalk = vi.fn();
vi.mock('./door', () => ({ engineUrl: () => engine, doorAuth: async () => ({}) }));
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
    ['a 429 from a door rate-limiting', answer({ error: 'slow down' }, 429)],
    ['a 408 from a proxy timing out', answer({ error: 'timeout' }, 408)],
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

  it('a yes from door A, then no answer from door B, is not owner (the previous yes is for the same door only)', async () => {
    const g = await gate();
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.isOwner()).toBe(true);
    engine = 'https://other.example/agent';
    expect(await g.refreshOwner(vi.fn(async () => { throw new TypeError('offline'); }) as never)).toBeNull();
    expect(g.isOwner()).toBe(false);
    expect(g.ownerBase()).toBeUndefined();
  });

  it('reports no answer as null, never as false', async () => {
    const g = await gate();
    expect(await g.refreshOwner(vi.fn(async () => { throw new TypeError('offline'); }) as never)).toBeNull();
    expect(await g.refreshOwner(answer({ owner: false }) as never)).toBe(false);
    expect(await g.refreshOwner(answer({ owner: true }) as never)).toBe(true);
  });

  it('approvals come over Talk only on the phone build, for an owner', async () => {
    const g = await gate();
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.approvalsOverTalk()).toBe(true);
    vi.stubEnv('VITE_REMOTE_AGENT', '');
    expect(g.approvalsOverTalk()).toBe(false);
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    await g.refreshOwner(answer({ owner: false }) as never);
    expect(g.approvalsOverTalk()).toBe(false);
  });

  it('the owner build keeps approvals on Talk', async () => {
    vi.stubEnv('VITE_OWNER_TALK', '1');
    const g = await gate();
    expect(g.approvalsOverTalk()).toBe(true);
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

  it('follows a door that changes while the person stays owner', async () => {
    engine = `${DOOR}/agent`;
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    const g = await gate();
    await g.refreshOwner(answer({ owner: true }) as never);
    await g.followOwner(true);
    expect(startTalk).toHaveBeenLastCalledWith(`${DOOR}/agent`);
    engine = 'https://other.example/agent';
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.ownerBase()).toBe('https://other.example/agent');
    await g.followOwner(true);
    expect(startTalk).toHaveBeenLastCalledWith('https://other.example/agent');
    vi.unstubAllEnvs();
  });

  it('starts Talk for an owner, and stops it when the door later says no', async () => {
    const { followOwner } = await gate();
    await followOwner(true);
    expect(startTalk).toHaveBeenCalledTimes(1);
    await followOwner(false);
    expect(stopTalk).toHaveBeenCalledTimes(1);
  });
});

describe('watchOwner: a door that does not answer is asked again', () => {
  const nothing = () => vi.fn<() => Promise<Response>>(async () => { throw new TypeError('offline'); });
  const listening: Record<string, () => void> = {};

  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    engine = `${DOOR}/agent`;
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    vi.stubGlobal('window', {
      addEventListener: (k: string, f: () => void) => { listening[k] = f; },
      removeEventListener: (k: string) => { delete listening[k]; },
    });
    vi.stubGlobal('document', {
      visibilityState: 'visible',
      addEventListener: (k: string, f: () => void) => { listening[k] = f; },
      removeEventListener: (k: string) => { delete listening[k]; },
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('retries after 5 s, doubling to a 60 s cap, and becomes owner once the door answers', async () => {
    const g = await gate();
    const get = nothing();
    const stop = g.watchOwner(get as never);
    await vi.advanceTimersByTimeAsync(0);
    expect(get).toHaveBeenCalledTimes(1);
    let calls = 1;
    for (const wait of [5000, 10000, 20000, 40000, 60000, 60000]) {
      await vi.advanceTimersByTimeAsync(wait - 1);
      expect(get).toHaveBeenCalledTimes(calls);
      await vi.advanceTimersByTimeAsync(1);
      expect(get).toHaveBeenCalledTimes(++calls);
    }
    get.mockImplementation(async () => new Response(JSON.stringify({ owner: true })));
    await vi.advanceTimersByTimeAsync(60000);
    expect(g.isOwner()).toBe(true);
    const done = get.mock.calls.length;
    await vi.advanceTimersByTimeAsync(300000);
    expect(get).toHaveBeenCalledTimes(done);
    stop();
  });

  it('an answer of no also ends the retries, and the wait starts over after an answer', async () => {
    const g = await gate();
    const get = nothing();
    const stop = g.watchOwner(get as never);
    await vi.advanceTimersByTimeAsync(5000 + 10000);
    expect(get).toHaveBeenCalledTimes(3);
    get.mockImplementation(async () => new Response(JSON.stringify({ owner: false })));
    await vi.advanceTimersByTimeAsync(20000);
    expect(get).toHaveBeenCalledTimes(4);
    get.mockImplementation(async () => { throw new TypeError('offline'); });
    listening.online();
    await vi.advanceTimersByTimeAsync(0);
    expect(get).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(5000);
    expect(get).toHaveBeenCalledTimes(6);
    stop();
  });

  it('an ask in flight when the app unmounts schedules no retry', async () => {
    const g = await gate();
    let fail: (e: Error) => void = () => {};
    const get = vi.fn(() => new Promise<Response>((_, reject) => { fail = reject; }));
    const stop = g.watchOwner(get as never);
    await vi.advanceTimersByTimeAsync(0);
    stop();
    fail(new TypeError('offline'));
    await vi.advanceTimersByTimeAsync(300000);
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('the app coming back while a retry waits leaves one timer, not two', async () => {
    const g = await gate();
    const get = nothing();
    const stop = g.watchOwner(get as never);
    await vi.advanceTimersByTimeAsync(0);
    listening.online();
    await vi.advanceTimersByTimeAsync(0);
    expect(get).toHaveBeenCalledTimes(2);
    // the first retry (5 s) was replaced by one 10 s after the second no-answer
    await vi.advanceTimersByTimeAsync(9999);
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(get).toHaveBeenCalledTimes(3);
    stop();
  });

  it('stops retrying and listening when the app unmounts', async () => {
    const g = await gate();
    const get = nothing();
    const stop = g.watchOwner(get as never);
    await vi.advanceTimersByTimeAsync(0);
    stop();
    await vi.advanceTimersByTimeAsync(300000);
    expect(get).toHaveBeenCalledTimes(1);
    expect(listening.online).toBeUndefined();
  });
});

describe('yesWasFirstAnswer: only the first question of the run opens Talk by itself', () => {
  beforeEach(() => {
    vi.resetModules();
    engine = `${DOOR}/agent`;
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
  });
  afterEach(() => vi.unstubAllEnvs());

  it('a yes to the first question is the first answer', async () => {
    const g = await gate();
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.yesWasFirstAnswer()).toBe(true);
  });

  it.each([
    ['no answer', vi.fn(async () => { throw new TypeError('offline'); })],
    ['a no', answer({ owner: false })],
  ])('a yes after %s is not', async (_name, first) => {
    const g = await gate();
    await g.refreshOwner(first as never);
    await g.refreshOwner(answer({ owner: true }) as never);
    expect(g.isOwner()).toBe(true);
    expect(g.yesWasFirstAnswer()).toBe(false);
  });

  it('the owner build never waits for an answer', async () => {
    vi.stubEnv('VITE_OWNER_TALK', '1');
    const g = await gate();
    expect(g.yesWasFirstAnswer()).toBe(true);
  });
});
