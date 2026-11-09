import { useEffect } from 'react';
import { Outlet, useLocation } from 'react-router';
import { Dock } from './Dock/Dock';
import { Sidebar } from './Sidebar/Sidebar';
import { StatusRibbon } from './StatusRibbon';
import { useAppStore } from '../lib/store';
import { ALL_AGENTS, useAgentEvents } from '../lib/useAgentEvents';
import { agentStreamWanted, isNarrow, phoneBuild } from '../lib/guest';

export function Layout() {
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  // The live agent feed outlives any tab: rows collect here whatever is on screen.
  const systemPanelOpen = useAppStore((s) => s.systemPanelOpen);
  const { pathname } = useLocation();
  const activeId = useAppStore((s) => s.activeId);
  // On a phone the panels overlay the chat, so choosing a page or a chat closes them.
  useEffect(() => {
    if (!isNarrow(window.innerWidth)) return;
    useAppStore.getState().setSidebarOpen(false);
    useAppStore.getState().setSystemPanelOpen(false);
  }, [pathname, activeId]);
  useAgentEvents(agentStreamWanted(phoneBuild()) ? ALL_AGENTS : undefined, (event) => useAppStore.getState().pushActivity({ source: 'agent', event }));

  return (
    <div className="flex flex-col h-full w-full overflow-hidden relative">
      <div className="hud-backdrop" aria-hidden="true" />
      <StatusRibbon />

      <div className="flex flex-1 min-h-0 relative z-10">
        <Sidebar />
        {sidebarOpen && (
          <div
            className="fixed inset-0 z-20 bg-black/40 md:hidden"
            onClick={() => useAppStore.getState().setSidebarOpen(false)}
          />
        )}
        <main className="flex-1 flex flex-col min-w-0 h-full relative overflow-hidden" style={{ background: 'transparent' }}>
          <div className="flex-1 flex flex-col min-w-0 min-h-0 relative z-[2]">
            <Outlet />
          </div>
        </main>
        {systemPanelOpen && (
          <div
            className="fixed inset-0 z-20 bg-black/40 md:hidden"
            onClick={() => useAppStore.getState().setSystemPanelOpen(false)}
          />
        )}
        <Dock />
      </div>
    </div>
  );
}
