import { beforeEach, describe, expect, it, vi } from 'vitest';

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

const agent = { id: 'a1', name: 'Scout', agent_type: 'r', config: {}, status: 'error', summary_memory: '', created_at: 1, updated_at: 2 } as never;
const event = { type: 'agent_tick_error', timestamp: 1700000000, data: { agent_id: 'a1' } } as never;

async function pushBoth(guest: boolean, showAdvancedPages: boolean) {
  const { setGuestMode } = await import('./guest');
  const { useAppStore } = await import('./store');
  setGuestMode(guest);
  useAppStore.getState().updateSettings({ showAdvancedPages });
  useAppStore.getState().pushNotification({ source: 'agent-error', agent });
  useAppStore.getState().pushNotification({ source: 'run', event });
  return useAppStore.getState().notifications.length;
}

describe('agent notices in guest mode', () => {
  it('a guest gets no agent-error or run notice until advanced pages are on', async () => {
    expect(await pushBoth(true, false)).toBe(0);
  });
  it('advanced pages bring them back', async () => {
    expect(await pushBoth(true, true)).toBe(2);
  });
  it('outside guest mode nothing changes', async () => {
    expect(await pushBoth(false, false)).toBe(2);
  });
});
