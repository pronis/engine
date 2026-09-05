import type { ComponentType } from 'react';
import { Link, useSearchParams } from 'react-router';
import { slotsIn } from '../../lib/surfaces';
import { SurfaceFrame } from '../SurfaceFrame';
import { ApprovalsTab } from './ApprovalsTab';
import { OverviewTab } from './OverviewTab';

interface TabSpec {
  source: string;
  empty: string;
  body: string;
}

// Tabs with a body of their own.
const BUILT: Record<string, ComponentType> = {
  overview: OverviewTab,
  approvals: ApprovalsTab,
};

// The rest: which source each answers to, and what would put something there.
const TABS: Record<string, TabSpec> = {
  activity: {
    source: 'agents-ws',
    empty: 'A running agent or a tool call puts a row here.',
    body: 'Runs, steps and tool calls land here.',
  },
  senses: {
    source: 'gateway',
    empty: 'A sense event from the gateway puts a row here.',
    body: 'The sense feed lands here.',
  },
  replay: {
    source: 'api',
    empty: 'A finished session puts a replay here.',
    body: 'Session replay lands here.',
  },
};

export function CockpitTabs() {
  const [params] = useSearchParams();
  const tabs = slotsIn('cockpit');
  const requested = params.get('tab');
  const active = tabs.find((t) => t.tab === requested) ?? tabs[0];
  const Built = BUILT[active.tab];
  const spec = TABS[active.tab];

  return (
    <div className="flex flex-col gap-4">
      <nav data-cockpit-tabs className="flex items-center gap-1" style={{ borderBottom: '1px solid var(--color-border)' }}>
        {tabs.map((t) => {
          const isActive = t.tab === active.tab;
          return (
            <Link
              key={t.id}
              to={`/cockpit?tab=${t.tab}`}
              data-cockpit-tab={t.tab}
              aria-current={isActive ? 'page' : undefined}
              className="px-3 py-2 text-sm -mb-px"
              style={{
                color: isActive ? 'var(--color-text)' : 'var(--color-text-secondary)',
                fontWeight: isActive ? 500 : 400,
                borderBottom: `2px solid ${isActive ? 'var(--color-accent)' : 'transparent'}`,
              }}
            >
              {t.title}
            </Link>
          );
        })}
      </nav>
      {Built ? (
        <Built />
      ) : (
        <SurfaceFrame source={spec.source} title={active.title} empty={spec.empty}>
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
            {spec.body}
          </p>
        </SurfaceFrame>
      )}
    </div>
  );
}
