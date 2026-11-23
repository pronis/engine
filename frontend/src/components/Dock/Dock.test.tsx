import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import type { SourceStatus } from '../../lib/sources';
import type { PendingApproval } from '../../lib/api';

const statuses = new Map<string, SourceStatus>();
vi.mock('../../lib/sources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/sources')>()),
  useSource: (id: string) => statuses.get(id) ?? { id, label: id, state: 'ok', since: 0 },
  useSourceRegistry: () => [...statuses.values()],
}));

const storeState: Record<string, unknown> = {
  savings: null,
  liveEnergy: null,
  optInEnabled: false,
  setOptInModalOpen: vi.fn(),
  openDock: vi.fn(),
  recordApprovalDecision: vi.fn(),
  approvalHistory: [],
  streamState: { isStreaming: false },
  notifications: [],
  unreadCount: 0,
  markRead: vi.fn(),
  activity: [],
};
vi.mock('../../lib/store', () => ({
  useAppStore: (selector: (s: Record<string, unknown>) => unknown) => selector(storeState),
}));

import { SystemTab } from './SystemTab';
import { ApprovalsTab } from './ApprovalsTab';
import { ApprovalsTab as CockpitApprovalsTab } from '../Cockpit/ApprovalsTab';
import { StatusRibbon } from '../StatusRibbon';
import { NowTab } from './NowTab';
import type { Notification } from '../../lib/notifications';

const render = (el: React.ReactElement) => renderToStaticMarkup(<MemoryRouter>{el}</MemoryRouter>);

const setSource = (id: string, status: Partial<SourceStatus>) =>
  statuses.set(id, { id, label: id, state: 'ok', since: Date.now() - 65000, ...status });

const approval: PendingApproval = {
  id: 'act-1',
  action_type: 'shell.exec',
  description: 'Run the nightly backup script',
  payload: { cmd: 'backup.sh' },
  permission_key: 'shell',
  tier: 'high',
  status: 'pending',
  created_at: new Date(Date.now() - 120000).toISOString(),
  expires_at: new Date(Date.now() + 120000).toISOString(),
};

// Any rendered value that is a bare zero: ">0<", "0.0", "$0". Tailwind classes like py-0.5 do not match.
const ZERO = /(>0<|\b0\.0\b|\$0)/;

describe('dock System tab', () => {
  it('ok: the values from the store', () => {
    storeState.savings = { total_calls: 12, total_prompt_tokens: 4000, total_completion_tokens: 2500, total_tokens: 6500, local_cost: 0.0012, per_provider: [] };
    storeState.liveEnergy = { power_w: 23.4, energy_j: 5400 };
    setSource('savings', { state: 'ok', label: 'Energy and cost' });
    const html = render(<SystemTab />);
    expect(html).toContain('data-surface="savings"');
    expect(html).toContain('>12<');
    expect(html).toContain('2.5K');
    expect(html).toContain('23.4');
    expect(html).toContain('$0.0012');
    expect(html).toContain('GPT-5.6 Sol');
  });

  it('offline: the chip, the verbatim error, and no numeric zeros anywhere', () => {
    storeState.savings = null;
    storeState.liveEnergy = null;
    setSource('savings', { state: 'offline', label: 'Energy and cost', detail: 'Failed: 503', fix: '/settings' });
    const html = render(<SystemTab />);
    expect(html).toContain('data-source-chip="savings"');
    expect(html).toContain('data-state="offline"');
    expect(html).toContain('Failed: 503');
    expect(html).toContain('href="/settings"');
    expect(html).not.toContain('Cost Comparison');
    expect(html).not.toMatch(ZERO);
  });

  it('absent is not offline', () => {
    setSource('savings', { state: 'absent', label: 'Energy and cost', detail: 'telemetry enabled on the server' });
    const html = render(<SystemTab />);
    expect(html).toContain('not configured');
    expect(html).toContain('needs telemetry enabled on the server');
    expect(html).not.toContain('unreachable');
  });
});

describe('dock Approvals tab', () => {
  it('ok: one row per pending action with approve and deny', () => {
    setSource('approvals', { state: 'ok', label: 'Approvals', data: [approval] });
    const html = render(<ApprovalsTab />);
    expect(html).toContain('1 pending');
    expect(html).toContain('data-approval="act-1"');
    expect(html).toContain('shell.exec');
    expect(html).toContain('Run the nightly backup script');
    expect(html).toContain('Approve');
    expect(html).toContain('Deny');
    expect(html).toContain('max-height:480px');
  });

  it('empty: the sentence, no rows', () => {
    setSource('approvals', { state: 'empty', label: 'Approvals', data: [] });
    const html = render(<ApprovalsTab />);
    expect(html).toContain('Nothing yet. A tool call that needs sign-off puts a row here.');
    expect(html).not.toContain('data-approval=');
  });

  it('offline: the chip and no rows, no zeros', () => {
    setSource('approvals', { state: 'offline', label: 'Approvals', detail: 'Failed: 503' });
    const html = render(<ApprovalsTab />);
    expect(html).toContain('data-source-chip="approvals"');
    expect(html).toContain('Failed: 503');
    expect(html).not.toContain('data-approval=');
    expect(html).not.toMatch(ZERO);
  });
});

describe('cockpit Approvals tab', () => {
  it('no height cap, and the session history under the queue', () => {
    setSource('approvals', { state: 'ok', label: 'Approvals', data: [approval] });
    storeState.approvalHistory = [{ action: { ...approval, id: 'act-0', description: 'Read the config file' }, decision: 'denied', decidedAt: Date.now() - 30000 }];
    const html = render(<CockpitApprovalsTab />);
    expect(html).toContain('data-approval="act-1"');
    expect(html).not.toContain('max-height');
    expect(html).toContain('data-approval-history');
    expect(html).toContain('Read the config file');
    expect(html).toContain('denied just now');
  });
});

describe('ribbon approvals count', () => {
  it('ok: a count that opens the dock', () => {
    statuses.clear();
    setSource('api', { state: 'ok', label: 'OpenJarvis backend' });
    setSource('approvals', { state: 'ok', label: 'Approvals', data: [approval, { ...approval, id: 'act-2' }] });
    const html = render(<StatusRibbon />);
    expect(html).toContain('data-approvals-count');
    expect(html).toContain('>2<');
    expect(html).not.toContain('data-source-chip="approvals"');
  });

  it('narrow screens: the menu button leads the ribbon and the dock toggle ends it', () => {
    statuses.clear();
    setSource('api', { state: 'ok', label: 'OpenJarvis backend' });
    const html = render(<StatusRibbon />);
    expect(html.indexOf('data-ribbon-menu')).toBeGreaterThan(-1);
    expect(html.indexOf('data-ribbon-menu')).toBeLessThan(html.indexOf('Idle'));
    expect(html.indexOf('data-ribbon-dock')).toBeGreaterThan(html.indexOf('data-ribbon-avatar'));
  });

  it('wide screens show one avatar: the ribbon hides its own while the open dock shows the large one', () => {
    statuses.clear();
    setSource('api', { state: 'ok', label: 'OpenJarvis backend' });
    storeState.systemPanelOpen = true;
    expect(render(<StatusRibbon />)).toMatch(/data-ribbon-avatar="true" class="[^"]*md:hidden/);
    storeState.systemPanelOpen = false;
    expect(render(<StatusRibbon />)).not.toMatch(/data-ribbon-avatar="true" class="[^"]*md:hidden/);
  });

  it('offline: the chip replaces the count', () => {
    statuses.clear();
    setSource('api', { state: 'ok', label: 'OpenJarvis backend' });
    setSource('approvals', { state: 'offline', label: 'Approvals', detail: 'Failed: 503' });
    const html = render(<StatusRibbon />);
    expect(html).not.toContain('data-approvals-count');
    expect(html).toContain('data-source-chip="approvals"');
    expect(html).toContain('Failed: 503');
  });
});

const note = (id: string, read = false): Notification => ({ id, level: 'error', title: `${id} is offline`, body: 'unreachable', ts: 1700000000000, read, action: { label: 'Fix', to: '/settings' } });

describe('notifications', () => {
  it('ribbon: the unread badge count matches the store and is absent at zero', () => {
    statuses.clear();
    setSource('api', { state: 'ok', label: 'OpenJarvis backend' });
    storeState.unreadCount = 0;
    expect(render(<StatusRibbon />)).not.toContain('data-notifications-unread');
    storeState.unreadCount = 3;
    const html = render(<StatusRibbon />);
    expect(html).toContain('data-notifications-unread');
    expect(html).toContain('>3<');
  });

  it('dock Now: the section above the live slice, unread bold, read dimmed, with the action', () => {
    setSource('agents-ws', { state: 'offline', label: 'Agent event stream', detail: 'WebSocket failed' });
    storeState.notifications = [note('source:api:offline:1'), note('source:speech:offline:1', true)];
    storeState.unreadCount = 1;
    const html = render(<NowTab />);
    expect(html.indexOf('data-notifications')).toBeLessThan(html.indexOf('data-surface="agents-ws"'));
    expect(html).toContain('1 unread');
    expect(html).toContain('data-notifications-read-all');
    expect(html).toContain('data-notification="source:api:offline:1" data-level="error" data-read="false"');
    expect(html).toContain('data-notification="source:speech:offline:1" data-level="error" data-read="true"');
    expect(html).toContain('href="/settings"');
    expect(html.match(/data-notification-close/g)).toHaveLength(2);
    expect(html).toContain('data-source-chip="agents-ws"');
  });

  it('dock Now: empty feed is a sentence, not nothing', () => {
    storeState.notifications = [];
    storeState.unreadCount = 0;
    const html = render(<NowTab />);
    expect(html).toContain('Nothing yet. A pending approval');
    expect(html).not.toContain('data-notifications-read-all');
  });
});
