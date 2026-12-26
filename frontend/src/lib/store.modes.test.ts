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

it('Image, Video and Deep Research are one mode at a time', async () => {
  const store = (await import('./store')).useAppStore;
  const modes = () => {
    const s = store.getState();
    return [s.deepResearch, s.imageMode, s.videoMode];
  };
  expect(modes()).toEqual([false, false, false]);
  store.getState().setVideoMode(true);
  expect(modes()).toEqual([false, false, true]);
  store.getState().setImageMode(true);
  expect(modes()).toEqual([false, true, false]);
  store.getState().setVideoMode(true);
  expect(modes()).toEqual([false, false, true]);
  store.getState().setDeepResearch(true);
  expect(modes()).toEqual([true, false, false]);
  store.getState().setVideoMode(true);
  expect(modes()).toEqual([false, false, true]);
  store.getState().setVideoMode(false);
  expect(modes()).toEqual([false, false, false]);
});

it('keeps the media block the door listed beside the models', async () => {
  const store = (await import('./store')).useAppStore;
  expect(store.getState().media).toBeNull();
  const media = { video: { model: 'v', running: false, available: true } };
  store.getState().setMedia(media);
  expect(store.getState().media).toEqual(media);
});

it('Video mode turns off when the door says video is no longer available', async () => {
  const store = (await import('./store')).useAppStore;
  const video = (available: boolean) => ({ video: { model: 'Wan', running: true, available } });
  store.getState().setMedia(video(true));
  store.getState().setVideoMode(true);
  store.getState().setMedia(video(true));
  expect(store.getState().videoMode).toBe(true);
  store.getState().setMedia(video(false));
  expect(store.getState().videoMode).toBe(false);
  store.getState().setVideoMode(true);
  store.getState().setMedia(null);
  expect(store.getState().videoMode).toBe(false);
});
