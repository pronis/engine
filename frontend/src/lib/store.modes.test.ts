import { afterEach, beforeEach, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(key: string): string | null { return this.store.get(key) ?? null; }
  setItem(key: string, value: string): void { this.store.set(key, String(value)); }
  removeItem(key: string): void { this.store.delete(key); }
}

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
});

it('Deep Research and Image are one mode at a time', async () => {
  const store = (await import('./store')).useAppStore;
  const modes = () => [store.getState().deepResearch, store.getState().imageMode];
  expect(modes()).toEqual([false, false]);
  store.getState().setImageMode(true);
  expect(modes()).toEqual([false, true]);
  store.getState().setDeepResearch(true);
  expect(modes()).toEqual([true, false]);
  store.getState().setImageMode(true);
  expect(modes()).toEqual([false, true]);
  store.getState().setImageMode(false);
  expect(modes()).toEqual([false, false]);
});
