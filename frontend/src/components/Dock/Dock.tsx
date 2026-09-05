import type { ComponentType } from 'react';
import { PanelRightClose, PanelRightOpen } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import type { DockTab } from '../../lib/store';
import { slotsIn } from '../../lib/surfaces';
import { AvatarOrb } from '../Avatar/AvatarOrb';
import { SurfaceFrame } from '../SurfaceFrame';
import { ApprovalsTab } from './ApprovalsTab';
import { SystemTab } from './SystemTab';

const DOCK_WIDTH = 300;
const RAIL_WIDTH = 40;

/** Until the activity normalizer lands, Now is the honest frame over the agent stream. */
function NowTab() {
  return (
    <SurfaceFrame source="agents-ws" title="Now" empty="A running agent or a tool call puts a row here.">
      <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
        Live runs, steps and tool calls land here.
      </p>
    </SurfaceFrame>
  );
}

const BODIES: Record<DockTab, ComponentType> = {
  now: NowTab,
  approvals: ApprovalsTab,
  system: SystemTab,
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
  const tabs = slotsIn('dock');
  const Body = BODIES[activeTab] ?? NowTab;

  return (
    <aside
      data-dock
      data-open={open ? 'true' : 'false'}
      className="flex flex-col h-full shrink-0 overflow-hidden transition-all duration-200 ease-in-out"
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
                const isActive = t.tab === activeTab;
                return (
                  <button
                    key={t.id}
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
          <Body />
        </div>
      )}
    </aside>
  );
}
