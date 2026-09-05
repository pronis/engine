import type { ComponentType } from 'react';
import { Link, useSearchParams } from 'react-router';
import { groupTabs, useSlots } from '../../lib/surfaces';
import type { SurfaceSlot } from '../../lib/surfaces';
import { SurfaceFrame } from '../SurfaceFrame';
import { ActivityTab } from './ActivityTab';
import { ApprovalsTab } from './ApprovalsTab';
import { AuthoredTab, usePages } from './AuthoredTab';
import { OverviewTab } from './OverviewTab';

interface TabSpec {
  source: string;
  empty: string;
  body: string;
}

// Slots with a body of their own, by slot id: the tab key is the layout's to change.
const BUILT: Record<string, ComponentType> = {
  'cockpit-overview': OverviewTab,
  'cockpit-activity': ActivityTab,
  'cockpit-approvals': ApprovalsTab,
};

// The rest: which source each answers to, and what would put something there.
const TABS: Record<string, TabSpec> = {
  'cockpit-senses': {
    source: 'gateway',
    empty: 'A sense event from the gateway puts a row here.',
    body: 'The sense feed lands here.',
  },
  'cockpit-replay': {
    source: 'api',
    empty: 'A finished session puts a replay here.',
    body: 'Session replay lands here.',
  },
};

function CockpitSlot({ slot }: { slot: SurfaceSlot }) {
  const Built = BUILT[slot.id];
  if (Built) return <Built />;
  const spec = TABS[slot.id];
  if (!spec) return null;
  return (
    <SurfaceFrame source={spec.source} title={slot.title} empty={spec.empty}>
      <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
        {spec.body}
      </p>
    </SurfaceFrame>
  );
}

export function CockpitTabs() {
  const [params] = useSearchParams();
  // Overview is never removable, so there is always a first tab.
  const tabs = groupTabs(useSlots('cockpit'));
  // Authored pages come after the built-in tabs and are gone with the custom layer.
  const pages = usePages();
  const requested = params.get('tab');
  const activePage = pages.find((p) => p.tab === requested);
  const active = tabs.find((t) => t.tab === requested) ?? (activePage ? null : tabs[0]);
  const headers: { tab: string; title: string; page?: string }[] = [...tabs, ...pages.map((p) => ({ tab: p.tab, title: p.title, page: p.id }))];

  return (
    <div className="flex flex-col gap-4">
      <nav data-cockpit-tabs className="flex items-center gap-1" style={{ borderBottom: '1px solid var(--color-border)' }}>
        {headers.map((t) => {
          const isActive = t.tab === (active?.tab ?? activePage?.tab);
          return (
            <Link
              key={t.tab}
              to={`/cockpit?tab=${t.tab}`}
              data-cockpit-tab={t.tab}
              data-authored-tab={t.page}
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
      {active?.slots.map((s) => (
        <CockpitSlot key={s.id} slot={s} />
      ))}
      {activePage && <AuthoredTab key={activePage.id} page={activePage} />}
    </div>
  );
}
