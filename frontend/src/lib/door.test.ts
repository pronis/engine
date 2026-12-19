import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkDoor, doorModel, engineUrl, normalizeDoor, saveDoor, savedDoor } from './door';

const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
});

afterEach(() => {
  store.clear();
  vi.unstubAllEnvs();
});

describe('normalizeDoor', () => {
  it('keeps the origin of an https address and drops what a person pastes after it', () => {
    expect(normalizeDoor(' https://friend-box.example:18710/ ')).toBe('https://friend-box.example:18710');
    expect(normalizeDoor('https://friend-box.example:18710/agent')).toBe('https://friend-box.example:18710');
    expect(normalizeDoor('https://friend-box.example:18710/v1')).toBe('https://friend-box.example:18710');
  });
  it('refuses anything else', () => {
    for (const bad of ['', 'friend-box.example', 'http://friend-box.example:18710', 'https://friend-box.example/a/b', 'ftp://x']) {
      expect(normalizeDoor(bad)).toBeNull();
    }
  });
});

describe('engineUrl', () => {
  it('is the build\'s own address when one is compiled in, whatever is saved', () => {
    vi.stubEnv('VITE_API_URL', 'https://baked.example:1/agent');
    saveDoor('https://friend-box.example:18710');
    expect(engineUrl()).toBe('https://baked.example:1/agent');
  });
  it('is the saved door with /agent when none is compiled in, and empty before the first choice', () => {
    vi.stubEnv('VITE_API_URL', '');
    expect(engineUrl()).toBe('');
    saveDoor('https://friend-box.example:18710');
    expect(savedDoor()).toBe('https://friend-box.example:18710');
    expect(engineUrl()).toBe('https://friend-box.example:18710/agent');
  });
});

describe('checkDoor', () => {
  const door = 'https://friend-box.example:18710';
  const status = (code: number) => (async () => ({ status: code, ok: code < 400 })) as unknown as typeof fetch;
  it('is fine when the door answers', async () => {
    const get = vi.fn(status(200));
    expect(await checkDoor(door, get)).toBeNull();
    expect(get.mock.calls[0][0]).toBe(`${door}/agent/health`);
  });
  it('says why in plain words', async () => {
    expect(await checkDoor(door, status(403))).toContain('not sharing with you');
    expect(await checkDoor(door, status(401))).toContain('Tailscale');
    expect(await checkDoor(door, status(404))).toContain('not a Pronis');
    expect(await checkDoor(door, (async () => { throw new Error('x'); }) as typeof fetch)).toContain('Could not reach');
  });
});

describe('doorModel', () => {
  it('asks the desktop shell, and passes its plain-English reason on', async () => {
    expect(await doorModel('https://d', async () => 'm')).toBe('m');
    await expect(doorModel('https://d', async () => { throw 'Sharing is off.'; })).rejects.toThrow('Sharing is off.');
  });
});
