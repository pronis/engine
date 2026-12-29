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
  vi.doUnmock('./api');
});

it('every model refresh also refreshes the media block, so a late door shows the Video chip', async () => {
  const listing = vi.fn()
    .mockResolvedValueOnce({ models: [], media: null })
    .mockResolvedValueOnce({
      models: [{ id: 'm1' }],
      media: { video: { model: 'Wan', running: true, available: true } },
    });
  vi.doMock('./api', () => ({ fetchModelListing: listing }));
  const { loadModels } = await import('./loadModels');
  const store = (await import('./store')).useAppStore;
  await loadModels();
  expect(store.getState().media).toBeNull();
  await loadModels();
  expect(store.getState().media?.video?.model).toBe('Wan');
  expect(store.getState().models.map((m) => m.id)).toEqual(['m1']);
});
