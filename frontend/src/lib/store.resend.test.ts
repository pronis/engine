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
  it('keeps the chat until the composer takes it, then drops the message and everything after it, saved', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().resendFrom(id, 'u2', 'second question, edited');
    expect(useAppStore.getState().messages).toHaveLength(4);

    expect(useAppStore.getState().takeResend()?.content).toBe('second question, edited');
    expect(useAppStore.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1']);
    useAppStore.getState().loadMessages(id);
    expect(useAppStore.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1']);
    expect(useAppStore.getState().takeResend()).toBeNull();
  });

  it('a video asked again is a video again; its question rewritten follows the chips', async () => {
    const { useAppStore, id } = await chatOfFour();
    const s = useAppStore.getState();
    s.addMessage(id, { id: 'u3', role: 'user', content: 'a cat on a boat', timestamp: 0 });
    s.addMessage(id, {
      id: 'a3', role: 'assistant', content: '', timestamp: 0,
      toolCalls: [{ id: 't', tool: 'video_generate', arguments: '{}', status: 'error' }],
    });
    s.resendFrom(id, 'u3', 'a cat on a boat');
    expect(useAppStore.getState().resend?.tool).toBe('video_generate');
    s.resendFrom(id, 'u3', 'what was that?');
    expect(useAppStore.getState().resend?.tool).toBeUndefined();
    s.resendFrom(id, 'u1', 'first question');
    expect(useAppStore.getState().resend?.tool).toBeUndefined();
  });

  it('dropped, it changes nothing', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().resendFrom(id, 'u2', 'second question');
    useAppStore.getState().dropResend();
    expect(useAppStore.getState().takeResend()).toBeNull();
    expect(useAppStore.getState().messages).toHaveLength(4);
  });

  it('changes nothing for an unknown message or empty text', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().resendFrom(id, 'nope', 'x');
    useAppStore.getState().resendFrom(id, 'u2', '   ');

    expect(useAppStore.getState().messages).toHaveLength(4);
    expect(useAppStore.getState().takeResend()).toBeNull();
  });
});

describe('queued messages', () => {
  it('stay queued across a reload and are taken once, joined, leaving the tail clear', async () => {
    const { useAppStore, id } = await chatOfFour();
    const s = useAppStore.getState();
    s.addMessage(id, { id: 'q1', role: 'user', content: 'one', timestamp: 0 });
    s.addMessage(id, { id: 'q2', role: 'user', content: 'two', timestamp: 0 });
    s.markQueued(id, 'q1');
    s.markQueued(id, 'q2');

    vi.resetModules();
    const { useAppStore: reloaded } = await import('./store');
    reloaded.getState().loadMessages(id);
    expect(reloaded.getState().messages.filter((m) => m.queued).map((m) => m.id)).toEqual(['q1', 'q2']);

    expect(reloaded.getState().takeQueued(id)).toBe('one\n\ntwo');
    expect(reloaded.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1', 'u2', 'a2']);
    expect(reloaded.getState().takeQueued(id)).toBeNull();
  });

  it('removeMessage drops one message, saved', async () => {
    const { useAppStore, id } = await chatOfFour();
    useAppStore.getState().removeMessage(id, 'a2');
    useAppStore.getState().loadMessages(id);
    expect(useAppStore.getState().messages.map((m) => m.id)).toEqual(['u1', 'a1', 'u2']);
  });
});
