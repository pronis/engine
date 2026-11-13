import { describe, expect, it } from 'vitest';
import { NOTIFICATIONS_CAP, appendNotification, reduceNotifications, sourceNoticeListener, toNotification, unreadCount } from './notifications';
import type { NotificationInput } from './notifications';
import type { Notification } from './notifications';
import type { ManagedAgent, PendingApproval } from './api';
import type { SourceRegistry, SourceStatus } from './sources';

const approval: PendingApproval = {
  id: 'act-1',
  action_type: 'shell.exec',
  description: 'Run the nightly backup script',
  payload: {},
  permission_key: 'shell',
  tier: 'high',
  status: 'pending',
  created_at: '2026-09-05T10:00:00.000Z',
  expires_at: '2026-09-05T10:05:00.000Z',
};

const agent: ManagedAgent = {
  id: 'a1',
  name: 'Scout',
  agent_type: 'research',
  config: {},
  status: 'error',
  summary_memory: 'rate limited',
  created_at: 1700000000,
  updated_at: 1700000100,
};

const offline = (since: number): SourceStatus => ({ id: 'api', label: 'OpenJarvis backend', state: 'offline', since, detail: 'unreachable', fix: '/settings' });

describe('notification normalizer', () => {
  it('each input shape becomes the expected notification', () => {
    expect(toNotification({ source: 'approval', approval })).toEqual({
      id: 'approval:act-1',
      level: 'warning',
      title: 'Approval needed: shell.exec',
      body: 'Run the nightly backup script',
      ts: Date.parse('2026-09-05T10:00:00.000Z'),
      read: false,
      action: { label: 'Review', to: '/cockpit?tab=approvals' },
    });
    expect(toNotification({ source: 'agent-error', agent })).toEqual({
      id: 'agent-error:a1:1700000100000',
      level: 'error',
      title: 'Scout entered error',
      body: 'rate limited',
      ts: 1700000100000,
      read: false,
      action: { label: 'Open agent', to: '/agents' },
    });
    expect(toNotification({ source: 'source', status: offline(1700000000000) })).toEqual({
      id: 'source:api:offline:1700000000000',
      level: 'error',
      title: 'OpenJarvis backend is offline',
      body: 'unreachable',
      ts: 1700000000000,
      read: false,
      action: { label: 'Fix', to: '/settings' },
    });
    expect(toNotification({ source: 'run', event: { type: 'agent_tick_end', timestamp: 1700000003, data: { agent_id: 'a1', agent_name: 'Scout', duration: 3 } } })).toEqual({
      id: 'run:a1:1700000003000',
      level: 'success',
      title: 'Scout run finished',
      body: 'Run finished in 3.0s',
      ts: 1700000003000,
      read: false,
      action: { label: 'Activity', to: '/cockpit?tab=activity' },
    });
    expect(toNotification({ source: 'run', event: { type: 'agent_tick_error', timestamp: 1700000004, data: { agent: 'a1', error: 'boom' } } })).toMatchObject({
      id: 'run:a1:1700000004000',
      level: 'error',
      title: 'a1 run failed',
      body: 'boom',
    });
  });

  it('inputs that are not news produce nothing', () => {
    expect(toNotification({ source: 'source', status: { ...offline(1), state: 'ok' } })).toBeNull();
    expect(toNotification({ source: 'source', status: { ...offline(1), state: 'absent' } })).toBeNull();
    expect(toNotification({ source: 'agent-error', agent: { ...agent, status: 'running' } })).toBeNull();
    expect(toNotification({ source: 'run', event: { type: 'agent_tick_start', timestamp: 1, data: {} } })).toBeNull();
    expect(toNotification({ source: 'gateway', frame: { type: 'CUSTOM', name: 'telemetry', value: { title: 'x' } } })).toBeNull();
  });

  it('a gateway notification frame passes through only when a gateway is configured', () => {
    const frame = { type: 'CUSTOM', name: 'notification', value: { id: 'g1', level: 'success', title: 'Deploy done', body: 'v2 is live', ts: 1700000005, action: { label: 'See', to: '/cockpit' } } };
    const env = import.meta.env as Record<string, unknown>;
    const prev = env.VITE_AGUI_URL;
    env.VITE_AGUI_URL = '';
    expect(toNotification({ source: 'gateway', frame })).toBeNull();
    env.VITE_AGUI_URL = 'http://127.0.0.1:18700';
    expect(toNotification({ source: 'gateway', frame })).toEqual({
      id: 'gateway:g1',
      level: 'success',
      title: 'Deploy done',
      body: 'v2 is live',
      ts: 1700000005000,
      read: false,
      action: { label: 'See', to: '/cockpit' },
    });
    // An unknown level and no id still land, as info.
    expect(toNotification({ source: 'gateway', frame: { name: 'notification', value: { title: 'hi', level: 'loud' } } }, 42)).toMatchObject({ id: 'gateway:hi:42', level: 'info', ts: 42 });
    env.VITE_AGUI_URL = prev;
  });

  it('the same id twice is one entry, and the list is returned as-is', () => {
    const one = reduceNotifications([{ source: 'approval', approval }]);
    const two = reduceNotifications([{ source: 'approval', approval }], one);
    expect(two).toBe(one);
    expect(two).toHaveLength(1);
  });

  it('a source flapping offline → ok → offline is two entries, not one', () => {
    const list = reduceNotifications([
      { source: 'source', status: offline(1000) },
      { source: 'source', status: offline(1000) },
      { source: 'source', status: { ...offline(2000), state: 'ok' } },
      { source: 'source', status: offline(3000) },
      { source: 'source', status: offline(3000) },
    ]);
    expect(list.map((n) => n.id)).toEqual(['source:api:offline:3000', 'source:api:offline:1000']);
  });

  it('newest first, capped, and the unread count follows read flags', () => {
    let list: Notification[] = [];
    for (let i = 0; i < NOTIFICATIONS_CAP + 5; i++) {
      list = appendNotification(list, { id: `n${i}`, level: 'info', title: `n${i}`, body: '', ts: i, read: i % 2 === 0 });
    }
    expect(list).toHaveLength(NOTIFICATIONS_CAP);
    expect(list[0].id).toBe(`n${NOTIFICATIONS_CAP + 4}`);
    expect(unreadCount(list)).toBe(NOTIFICATIONS_CAP / 2);
  });
});

describe('source notices while the engine starts', () => {
  // A stand-in registry: the listener reads only get() and getAll().
  const fakeRegistry = (states: Record<string, SourceStatus>, refresh: (id: string) => void = () => {}): SourceRegistry => ({
    subscribe: () => () => {},
    subscribeAll: () => () => {},
    get: (id) => states[id],
    getAll: () => Object.values(states),
    refresh: async (id) => refresh(id),
  });
  const settle = () => new Promise((r) => setTimeout(r, 0));

  it('raises nothing until the backend has answered once, then raises a later outage', async () => {
    const states: Record<string, SourceStatus> = {
      api: offline(1000),
      approvals: { id: 'approvals', label: 'Approvals', state: 'offline', since: 1000, detail: 'Load failed' },
    };
    const pushed: NotificationInput[] = [];
    const onSources = sourceNoticeListener(fakeRegistry(states), true, (i) => pushed.push(i));

    onSources();
    onSources();
    expect(pushed).toEqual([]);

    states.api = { ...offline(2000), state: 'ok' };
    states.approvals = { ...states.approvals, state: 'ok', since: 2000 };
    onSources();
    await settle();
    expect(pushed.length).toBe(2);
    expect(reduceNotifications(pushed)).toEqual([]);

    states.api = offline(3000);
    onSources();
    expect(reduceNotifications(pushed).map((n) => n.id)).toEqual(['source:api:offline:3000']);
  });

  it('asks every source again once the backend answers, so a probe from boot is not news', async () => {
    const savings: SourceStatus = { id: 'savings', label: 'Energy and cost', state: 'offline', since: 1000, detail: 'Load failed' };
    const states: Record<string, SourceStatus> = { api: { ...offline(2000), state: 'ok' }, savings };
    const asked: string[] = [];
    const pushed: NotificationInput[] = [];
    const onSources = sourceNoticeListener(
      fakeRegistry(states, (id) => {
        asked.push(id);
        if (id === 'savings') states.savings = { ...savings, state: 'ok', since: 2500, detail: undefined };
      }),
      true,
      (i) => pushed.push(i),
    );

    onSources();
    await settle();
    expect(asked).toContain('savings');
    expect(pushed.length).toBeGreaterThan(0);
    expect(reduceNotifications(pushed)).toEqual([]);
  });

  it('raises nothing for a source that is starting', () => {
    const starting: SourceStatus = { id: 'speech', label: 'Speech backend', state: 'starting', since: 1000, detail: 'Load failed' };
    expect(toNotification({ source: 'source', status: starting })).toBeNull();
  });

  it('still raises a source that stays down after the backend answers', async () => {
    const states: Record<string, SourceStatus> = {
      api: { ...offline(2000), state: 'ok' },
      savings: { id: 'savings', label: 'Energy and cost', state: 'offline', since: 1000, detail: 'HTTP 500' },
    };
    const pushed: NotificationInput[] = [];
    const onSources = sourceNoticeListener(fakeRegistry(states), true, (i) => pushed.push(i));

    onSources();
    await settle();
    expect(reduceNotifications(pushed).map((n) => n.id)).toEqual(['source:savings:offline:1000']);
  });
});
