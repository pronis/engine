import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import type { ActivityRow } from '../../lib/activity';
import type { SourceStatus } from '../../lib/sources';

const statuses = new Map<string, SourceStatus>();
vi.mock('../../lib/sources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/sources')>()),
  useSource: (id: string) => statuses.get(id) ?? { id, label: id, state: 'ok', since: 0 },
  useSourceRegistry: () => [...statuses.values()],
}));

const storeState: Record<string, unknown> = { activity: [], clearActivity: vi.fn(), notifications: [], unreadCount: 0, markRead: vi.fn() };
vi.mock('../../lib/store', () => ({
  useAppStore: (selector: (s: Record<string, unknown>) => unknown) => selector(storeState),
}));

import { ActivityTab } from './ActivityTab';
import { NOW_ROWS, NowTab } from '../Dock/NowTab';

const render = (el: React.ReactElement) => renderToStaticMarkup(<MemoryRouter>{el}</MemoryRouter>);

const setWs = (status: Partial<SourceStatus>) =>
  statuses.set('agents-ws', { id: 'agents-ws', label: 'Agent event stream', state: 'ok', since: Date.now() - 65000, fix: '/settings', ...status });

const row = (id: string, over: Partial<ActivityRow> = {}): ActivityRow => ({
  id, kind: 'tool', label: 'read_file', detail: '{"path":"notes.md"} → # notes', ts: 1700000000000, status: 'success', ...over,
});

describe('cockpit Activity tab', () => {
  it('offline: the rows already collected stay under the chip that says the stream dropped and since when', () => {
    storeState.activity = [row('tool:1'), row('run:a1:2', { kind: 'run', label: 'Scout', detail: 'Run failed: budget exhausted', status: 'error' })];
    setWs({ state: 'offline', detail: 'WebSocket to ws://x/v1/agents/events failed to open' });
    const html = render(<ActivityTab />);
    expect(html).toContain('data-surface="agents-ws"');
    expect(html).toContain('data-state="offline"');
    expect(html).toContain('data-source-chip="agents-ws"');
    expect(html).toContain('WebSocket to ws://x/v1/agents/events failed to open');
    expect(html).toContain('>1m<');
    expect(html).toContain('data-activity-row="tool:1"');
    expect(html).toContain('data-activity-row="run:a1:2"');
    expect(html).toContain('budget exhausted');
    expect(html).toContain('data-activity-copy');
    expect(html).toContain('data-activity-clear');
    expect(html).toContain('2 rows');
  });

  it('absent is not offline, and still keeps the rows', () => {
    storeState.activity = [row('tool:1')];
    setWs({ state: 'absent', detail: 'an agent event stream on the server' });
    const html = render(<ActivityTab />);
    expect(html).toContain('not configured');
    expect(html).not.toContain('unreachable');
    expect(html).toContain('data-activity-row="tool:1"');
  });

  it('ok with nothing collected: the sentence, the filters, no rows', () => {
    storeState.activity = [];
    setWs({ state: 'ok' });
    const html = render(<ActivityTab />);
    expect(html).toContain('Nothing yet. A running agent, a tool call or a chat turn puts a row here.');
    expect(html).toContain('data-activity-filter="tool"');
    expect(html).not.toContain('data-activity-row=');
  });
});

describe('dock Now tab', () => {
  it('shows only the newest rows, live, and keeps them when the stream is offline', () => {
    storeState.activity = Array.from({ length: NOW_ROWS + 5 }, (_, i) => row(`r${i}`, { ts: 1700000000000 + i }));
    setWs({ state: 'offline', detail: 'unreachable' });
    const html = render(<NowTab />);
    expect(html).toContain('data-source-chip="agents-ws"');
    expect(html).not.toContain('data-activity-row="r4"');
    expect(html).toContain('data-activity-row="r5"');
    expect(html).toContain(`data-activity-row="r${NOW_ROWS + 4}"`);
    expect((html.match(/data-activity-row=/g) ?? []).length).toBe(NOW_ROWS);
  });
});
