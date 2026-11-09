import type { ComponentType } from 'react';
import { PanelRightClose, PanelRightOpen } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import type { DockTab } from '../../lib/store';
import { groupTabs, useSlots } from '../../lib/surfaces';
import { AvatarOrb } from '../Avatar/AvatarOrb';
import { ApprovalsTab } from './ApprovalsTab';
import { NowTab } from './NowTab';
import { SystemTab } from './SystemTab';

const DOCK_WIDTH = 300;
const RAIL_WIDTH = 40;

// By slot id: the tab a slot lives in is the layout's to change.
const BODIES: Record<string, ComponentType> = {
  'dock-now': NowTab,
  'dock-approvals': ApprovalsTab,
  'dock-system': SystemTab,
};

/**
 * The "now" zone: what is happening this minute, beside the conversation.
 * Collapsible to a rail, never load-bearing; ⌘/Ctrl+I toggles it.
 */
export function Dock() {
  const open = useAppStore((s) => s.systemPanelOpen);
  const activeTab = useAppStore((s) => s.dockTab);
  const toggle = useAppStore((s) => s.toggleSystemPanel);
  const setDockTab = useAppStore((s) => s.setDockTab);
  const tabs = groupTabs(useSlots('dock'));
  // A persisted tab the layout hid falls back to the first one left.
  const active = tabs.find((t) => t.tab === activeTab) ?? tabs[0];

  return (
    <aside
      data-dock
      data-open={open ? 'true' : 'false'}
      className={`flex flex-col h-full shrink-0 overflow-hidden transition-all duration-200 ease-in-out ${
        open ? 'max-md:fixed max-md:top-12 max-md:bottom-0 max-md:h-auto max-md:right-0 max-md:z-30 max-md:max-w-[85vw]' : 'max-md:hidden'
      }`}
      style={{
        width: open ? DOCK_WIDTH : RAIL_WIDTH,
        background: 'var(--color-sidebar)',
        borderLeft: '1px solid var(--color-border)',
        backdropFilter: 'blur(20px)',
        WebkitBackdropFilter: 'blur(20px)',
      }}
    >
      <div className="flex items-center gap-2 px-2 py-2 shrink-0" style={{ borderBottom: '1px solid var(--color-border)' }}>
        <button
          data-dock-toggle
          onClick={toggle}
          className="p-1.5 rounded-md transition-colors cursor-pointer shrink-0"
          style={{ color: 'var(--color-text-tertiary)' }}
          title={`${open ? 'Collapse' : 'Open'} dock (${navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'}+I)`}
        >
          {open ? <PanelRightClose size={16} /> : <PanelRightOpen size={16} />}
        </button>
        {open && (
          <>
            <nav data-dock-tabs className="flex items-center gap-1 flex-1 min-w-0">
              {tabs.map((t) => {
                const isActive = t.tab === active?.tab;
                return (
                  <button
                    key={t.tab}
                    data-dock-tab={t.tab}
                    aria-current={isActive ? 'true' : undefined}
                    onClick={() => setDockTab(t.tab as DockTab)}
                    className="px-2 py-1 text-xs rounded-md cursor-pointer"
                    style={{
                      color: isActive ? 'var(--color-text)' : 'var(--color-text-secondary)',
                      fontWeight: isActive ? 500 : 400,
                      background: isActive ? 'var(--color-bg-tertiary)' : 'transparent',
                    }}
                  >
                    {t.title}
                  </button>
                );
              })}
            </nav>
          </>
        )}
      </div>
      {open && (
        <div data-dock-avatar className="flex justify-center py-3 shrink-0" style={{ borderBottom: '1px solid var(--color-border)' }}>
          <AvatarOrb size="large" />
        </div>
      )}
      {open && (
        <div data-dock-body className="flex-1 min-h-0 overflow-y-auto p-3">
          {active?.slots.map((s) => {
            const Body = BODIES[s.id];
            return Body ? <Body key={s.id} /> : null;
          })}
        </div>
      )}
    </aside>
  );
}
