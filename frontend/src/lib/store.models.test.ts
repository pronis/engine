import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelInfo } from '../types';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }
}

const model = (id: string): ModelInfo => ({
  id,
  object: 'model',
  created: 0,
  owned_by: 'openjarvis',
});

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('setModels', () => {
  // HAI OS opens this page on the cockpit's model (`?model=`, url-token.ts), which the engine's
  // own list leaves out when it is another box's: dropping it left the page on no model at all.
  it('keeps the handed model selectable and selected when the list leaves it out', async () => {
    localStorage.setItem('openjarvis-settings', JSON.stringify({ defaultModel: 'shared/hai/local', handedModel: 'shared/hai/local' }));
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([]);

    expect(useAppStore.getState().models.map((m) => m.id)).toEqual(['shared/hai/local']);
    expect(useAppStore.getState().selectedModel).toBe('shared/hai/local');
  });

  it('never adds a saved default model that was not handed in', async () => {
    localStorage.setItem('openjarvis-settings', JSON.stringify({ defaultModel: 'gone-model' }));
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([]);

    expect(useAppStore.getState().models).toEqual([]);
  });

  it('does not select an embedding-only model', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('clears a missing selection when no chat fallback exists', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('deleted-chat-model');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('replaces an embedding selection with an available chat model', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('all-minilm:latest');

    useAppStore.getState().setModels([
      model('all-minilm:latest'),
      model('qwen3.5:4b'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
  });
});
