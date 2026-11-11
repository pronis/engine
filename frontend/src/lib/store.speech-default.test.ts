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

async function speechEnabled(): Promise<boolean> {
  return (await import('./store')).useAppStore.getState().settings.speechEnabled;
}

describe('microphone on by default', () => {
  it('is on for a fresh install', async () => {
    expect(await speechEnabled()).toBe(true);
  });

  it('turns on once for settings saved under the old off default', async () => {
    storage.setItem('openjarvis-settings', JSON.stringify({ speechEnabled: false, theme: 'dark' }));
    expect(await speechEnabled()).toBe(true);
  });

  it('keeps a switch-off made after the default moved', async () => {
    storage.setItem('openjarvis-settings', JSON.stringify({ speechEnabled: false, speechDefaultOn: true }));
    expect(await speechEnabled()).toBe(false);
  });
});
