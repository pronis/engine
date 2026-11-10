import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }
}

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
});

async function chatOfFour() {
  const { useAppStore } = await import('./store');
  const s = useAppStore.getState();
  const id = s.createConversation('m');
  for (const [mid, role, content] of [
    ['u1', 'user', 'first question'],
    ['a1', 'assistant', 'first answer'],
    ['u2', 'user', 'second question'],
    ['a2', 'assistant', 'second answer'],
  ] as const) {
    s.addMessage(id, { id: mid, role, content, timestamp: 0 });
  }
  return { useAppStore, id };
}

describe('resendFrom', () => {
  it('drops the message and everything after it, saved, and asks the composer once', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().resendFrom(id, 'u2', 'second question, edited');

    expect(useAppStore.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1']);
    useAppStore.getState().loadMessages(id);
    expect(useAppStore.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1']);
    expect(useAppStore.getState().takeResend()).toBe('second question, edited');
    expect(useAppStore.getState().takeResend()).toBeNull();
  });

  it('changes nothing for an unknown message or empty text', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().resendFrom(id, 'nope', 'x');
    useAppStore.getState().resendFrom(id, 'u2', '   ');

    expect(useAppStore.getState().messages).toHaveLength(4);
    expect(useAppStore.getState().takeResend()).toBeNull();
  });
});
