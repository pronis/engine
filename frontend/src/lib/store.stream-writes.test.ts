import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// A friend's phone heated while answers streamed: the whole conversation store
// was parsed and written to localStorage for every chunk (2026-12-24).
class CountingStorage {
  private store = new Map<string, string>();
  writes = 0;

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    if (key === 'openjarvis-conversations') this.writes += 1;
    this.store.set(key, String(value));
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }
}

let storage: CountingStorage;

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  storage = new CountingStorage();
  (globalThis as unknown as { localStorage: CountingStorage }).localStorage = storage;
});

afterEach(() => {
  vi.useRealTimers();
  (globalThis as unknown as { localStorage?: CountingStorage }).localStorage = undefined;
});

async function streamingConversation() {
  const store = (await import('./store')).useAppStore;
  const id = store.getState().createConversation('test-model');
  store.getState().addMessage(id, { id: 'a', role: 'assistant', content: '', timestamp: 1 });
  return { store, id };
}

function saved(id: string) {
  const raw = JSON.parse(storage.getItem('openjarvis-conversations') ?? '{}');
  return raw.conversations[id].messages.at(-1).content as string;
}

describe('streamed text and localStorage', () => {
  it('shows every chunk at once but writes the store at most once per flush window', async () => {
    const { store, id } = await streamingConversation();
    const before = storage.writes;
    let text = '';
    for (let i = 0; i < 200; i += 1) {
      text += `word${i} `;
      store.getState().updateLastAssistant(id, text);
      const { messages } = store.getState();
      expect(messages[messages.length - 1].content).toBe(text);
    }
    expect(storage.writes - before).toBe(0);
    vi.advanceTimersByTime(600);
    expect(storage.writes - before).toBe(1);
    expect(saved(id)).toBe(text);
  });

  it('never lets a following action save over text still waiting to be written', async () => {
    const { store, id } = await streamingConversation();
    store.getState().updateLastAssistant(id, 'the whole answer');
    store.getState().addMessage(id, { id: 'u2', role: 'user', content: 'next', timestamp: 2 });
    const raw = JSON.parse(storage.getItem('openjarvis-conversations') ?? '{}');
    expect(raw.conversations[id].messages.map((m: { content: string }) => m.content)).toEqual([
      'the whole answer',
      'next',
    ]);
  });

  it('writes the waiting text when the page is hidden', async () => {
    // The suite runs without a DOM: give the store the two event targets it listens on.
    const page = globalThis as unknown as { window?: EventTarget; document?: EventTarget };
    page.window = new EventTarget();
    page.document = Object.assign(new EventTarget(), { visibilityState: 'hidden' });
    try {
      const { store, id } = await streamingConversation();
      store.getState().updateLastAssistant(id, 'cut off by the lock screen');
      page.document.dispatchEvent(new Event('visibilitychange'));
      expect(saved(id)).toBe('cut off by the lock screen');
    } finally {
      delete page.window;
      delete page.document;
    }
  });
});
