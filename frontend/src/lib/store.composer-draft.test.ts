import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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

async function freshStore() {
  return (await import('./store')).useAppStore;
}

describe('composer draft', () => {
  it('a completed transcription lands in the draft and no message is sent', async () => {
    const store = await freshStore();
    const convId = store.getState().createConversation('test-model');
    const before = store.getState().messages.length;

    store.getState().acceptTranscript('  turn the lights off  ');

    const s = store.getState();
    expect(s.composerDraft).toBe('turn the lights off');
    expect(s.messages.length).toBe(before);
    expect(s.conversations.find((c) => c.id === convId)?.messages ?? []).toHaveLength(0);
    expect(s.streamState.isStreaming).toBe(false);
  });

  it('appends to what the user already typed, with one space', async () => {
    const store = await freshStore();
    store.getState().setComposerDraft('please');
    store.getState().acceptTranscript('turn the lights off');
    expect(store.getState().composerDraft).toBe('please turn the lights off');
  });

  it('an empty transcription leaves the draft alone', async () => {
    const store = await freshStore();
    store.getState().setComposerDraft('keep me');
    store.getState().acceptTranscript('   ');
    expect(store.getState().composerDraft).toBe('keep me');
  });

  it('setComposerDraft takes an updater like useState', async () => {
    const store = await freshStore();
    store.getState().setComposerDraft('a');
    store.getState().setComposerDraft((prev) => `${prev}b`);
    expect(store.getState().composerDraft).toBe('ab');
  });
});

describe('paste limit setting', () => {
  it('defaults to 6000 tokens', async () => {
    const store = await freshStore();
    expect(store.getState().settings.pasteLimitTokens).toBe(6000);
  });
});
