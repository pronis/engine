import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  const m = new Map<string, string>();
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
  };
});

import { markAnsweringInterrupted, useAppStore } from './store';

const KEY = 'openjarvis-conversations';
const seed = (messages: unknown[]) =>
  localStorage.setItem(
    KEY,
    JSON.stringify({
      version: 1,
      activeId: 'c',
      conversations: { c: { id: 'c', title: 't', createdAt: 0, updatedAt: 0, model: 'm', messages } },
    }),
  );
const saved = () => JSON.parse(localStorage.getItem(KEY)!).conversations.c.messages;

describe('an answer cut off by the app closing', () => {
  beforeEach(() => localStorage.removeItem(KEY));

  it('is marked interrupted on the next launch, and its question is not taken back for sending', () => {
    seed([
      { id: 'q', role: 'user', content: 'research this', timestamp: 0 },
      { id: 'a', role: 'assistant', content: '', timestamp: 0, answering: true },
    ]);
    markAnsweringInterrupted();
    const [q, a] = saved();
    expect(a.interrupted).toBe(true);
    expect(a.answering).toBeUndefined();
    expect(q.queued).toBeUndefined();
    expect(useAppStore.getState().takeQueued('c')).toBeNull();
    expect(saved()).toHaveLength(2);
  });

  it('leaves no tool call running, even in an answer already marked', () => {
    seed([
      {
        id: 'a', role: 'assistant', content: '', timestamp: 0, interrupted: true,
        toolCalls: [
          { id: 't1', tool: 'web_search', arguments: '{}', status: 'success' },
          { id: 't2', tool: 'video_generate', arguments: '{}', status: 'running' },
        ],
      },
    ]);
    markAnsweringInterrupted();
    expect(saved()[0].toolCalls.map((t: { status: string }) => t.status)).toEqual(['success', 'error']);
  });

  it('leaves a finished answer alone', () => {
    seed([
      { id: 'q', role: 'user', content: 'hi', timestamp: 0 },
      { id: 'a', role: 'assistant', content: 'hello', timestamp: 0 },
    ]);
    markAnsweringInterrupted();
    expect(saved()[1].interrupted).toBeUndefined();
  });

  it('a message typed while the server was down is still taken for sending', () => {
    seed([{ id: 'q', role: 'user', content: 'later', timestamp: 0, queued: true }]);
    markAnsweringInterrupted();
    expect(useAppStore.getState().takeQueued('c')).toBe('later');
  });

  it('finishing an answer clears its marker', () => {
    seed([
      { id: 'q', role: 'user', content: 'hi', timestamp: 0 },
      { id: 'a', role: 'assistant', content: '', timestamp: 0, answering: true },
    ]);
    useAppStore.getState().updateLastAssistant('c', 'done', undefined, undefined, { total_ms: 1 } as never);
    expect(saved()[1].answering).toBeUndefined();
  });
});
