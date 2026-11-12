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

const offline = (id: string) => ({ source: 'source', status: { id, label: id, state: 'offline', since: 5, detail: 'unreachable' } }) as never;
const approval = { source: 'approval', approval: { id: 'p1', action_type: 'send', description: 'd', created_at: '2026-11-12T08:00:00Z' } } as never;

async function pushAll(guest: boolean, showAdvancedPages: boolean) {
  const { setGuestMode } = await import('./guest');
  const { useAppStore } = await import('./store');
  setGuestMode(guest);
  useAppStore.getState().updateSettings({ showAdvancedPages });
  for (const input of [offline('api'), offline('approvals'), offline('savings'), approval]) {
    useAppStore.getState().pushNotification(input);
  }
  return useAppStore.getState().notifications.map((n) => n.id);
}

describe('only what matters to a guest', () => {
  it('a guest hears only that the app cannot reach its engine', async () => {
    expect(await pushAll(true, false)).toEqual(['source:api:offline:5']);
  });
  it('advanced pages bring back approvals and the other sources', async () => {
    expect(await pushAll(true, true)).toHaveLength(4);
  });
  it('outside guest mode nothing changes', async () => {
    expect(await pushAll(false, false)).toHaveLength(4);
  });
});

describe('closing a notification', () => {
  it('removes it, and the same input pushed again stays closed', async () => {
    const { useAppStore } = await import('./store');
    const s = useAppStore.getState();
    s.pushNotification(offline('api'));
    expect(useAppStore.getState().unreadCount).toBe(1);
    useAppStore.getState().dismissNotification('source:api:offline:5');
    expect(useAppStore.getState().notifications).toEqual([]);
    expect(useAppStore.getState().unreadCount).toBe(0);
    useAppStore.getState().pushNotification(offline('api'));
    expect(useAppStore.getState().notifications).toEqual([]);
  });
});
