import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(key: string): string | null { return this.store.get(key) ?? null; }
  setItem(key: string, value: string): void { this.store.set(key, String(value)); }
  removeItem(key: string): void { this.store.delete(key); }
}

let storage: MemoryStorage;

beforeEach(() => {
  vi.resetModules();
  storage = new MemoryStorage();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = storage;
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
});

const load = async () => (await import('./store')).useAppStore;

describe('hey jarvis wake setting', () => {
  it('is off, with a 4 s quiet, on a fresh install', async () => {
    const { wakeEnabled, wakeQuietS } = (await load()).getState().settings;
    expect(wakeEnabled).toBe(false);
    expect(wakeQuietS).toBe(4);
  });

  it('persists a choice for the device', async () => {
    (await load()).getState().updateSettings({ wakeEnabled: true, wakeQuietS: 6 });
    expect(JSON.parse(storage.getItem('openjarvis-settings') as string)).toMatchObject({ wakeEnabled: true, wakeQuietS: 6 });
    vi.resetModules();
    const { wakeEnabled, wakeQuietS } = (await load()).getState().settings;
    expect([wakeEnabled, wakeQuietS]).toEqual([true, 6]);
  });
});
