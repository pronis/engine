import { useEffect, useState } from 'react';
import { Bell, BellDot, PanelLeft, PanelRightClose, PanelRightOpen } from 'lucide-react';
import { useAppStore } from '../lib/store';
import { fetchManagedAgents } from '../lib/api';
import { useSource, useSourceRegistry } from '../lib/sources';
import { useLayout } from '../lib/surfaces';
import { SourceChip } from './SurfaceFrame';
import { phoneBuild } from '../lib/guest';
import { AvatarOrb } from './Avatar/AvatarOrb';

type PulseState = 'idle' | 'inferencing' | 'agent-active';

const PULSE_CONFIG: Record<PulseState, { color: string; animation: string; label: string }> = {
  idle: {
    color: 'color-mix(in srgb, var(--color-accent) 22%, transparent)',
    animation: 'none',
    label: 'Idle',
  },
  inferencing: {
    color: 'var(--color-accent)',
    animation: 'pulse-glow 2s ease-in-out infinite',
    label: 'Inferencing',
  },
  'agent-active': {
    color: 'var(--color-accent-purple)',
    animation: 'pulse-travel 3s linear infinite',
    label: 'Agent active',
  },
};

/**
 * The state zone: is anything running, is anything impaired. Always
 * rendered — it has the most to say when the backend is gone.
 */
export function StatusRibbon() {
  const isStreaming = useAppStore((s) => s.streamState.isStreaming);
  const openDock = useAppStore((s) => s.openDock);
  const toggleSidebar = useAppStore((s) => s.toggleSidebar);
  const toggleSystemPanel = useAppStore((s) => s.toggleSystemPanel);
  const dockOpen = useAppStore((s) => s.systemPanelOpen);
  const unread = useAppStore((s) => s.unreadCount);
  const api = useSource('api');
  const approvals = useSource('approvals');
  const statuses = useSourceRegistry();
  const layout = useLayout();
  const [hasRunningAgent, setHasRunningAgent] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  // Downtime on the chips ticks even when no source changes.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (api.state === 'offline' || api.state === 'starting') {
      setHasRunningAgent(false);
      return;
    }
    const check = () =>
      fetchManagedAgents()
        .then((agents) => setHasRunningAgent(agents.some((a) => a.status === 'running')))
        .catch(() => setHasRunningAgent(false));
    check();
    const interval = setInterval(check, 30000);
    return () => clearInterval(interval);
  }, [api.state]);

  let state: PulseState = 'idle';
  if (isStreaming) state = 'inferencing';
  if (hasRunningAgent) state = 'agent-active';
  const config = PULSE_CONFIG[state];
  const isTravel = state === 'agent-active';
  const impaired = statuses.filter((s) => s.state === 'offline' || s.state === 'absent' || s.state === 'starting');
  // A malformed ui.json is a chip here, never a changed layout.
  if (layout.status) impaired.push(layout.status);
  // A count only when the queue is readable; otherwise its chip above is the answer,
  // so a hidden queue never reads as an empty one.
  const pendingCount = approvals.state === 'ok' || approvals.state === 'empty'
    ? (Array.isArray(approvals.data) ? approvals.data.length : 0)
    : null;

  return (
    <div
      data-ribbon
      data-pulse={state}
      className="relative shrink-0 z-20 flex items-center gap-3 max-md:gap-1.5 px-3 max-md:px-2 h-9 max-md:h-12 text-xs"
      style={{
        background: 'var(--color-sidebar)',
        borderBottom: '1px solid var(--color-border)',
        backdropFilter: 'blur(20px)',
        WebkitBackdropFilter: 'blur(20px)',
      }}
    >
      <div
        aria-hidden="true"
        className="absolute top-0 left-0 right-0 h-[3px]"
        style={{
          background: isTravel
            ? `linear-gradient(90deg, transparent, ${config.color}, transparent)`
            : `linear-gradient(90deg, transparent 5%, ${config.color} 30%, ${config.color} 70%, transparent 95%)`,
          backgroundSize: isTravel ? '200% 100%' : '100% 100%',
          animation: config.animation,
        }}
      />
      {/* Narrow screens: the menu and dock toggles live here, not in a floating row over the chat. */}
      <button
        data-ribbon-menu
        onClick={toggleSidebar}
        aria-label="Menu"
        className="md:hidden shrink-0 flex items-center justify-center rounded-lg cursor-pointer"
        style={{ color: 'var(--color-text-secondary)' }}
      >
        <PanelLeft size={20} />
      </button>
      {/* On a phone the pulse stripe above shows the state; the word would only take chip room. */}
      <span className="shrink-0 font-medium max-md:sr-only" style={{ color: 'var(--color-text-secondary)' }}>
        {config.label}
      </span>
      <div data-ribbon-chips className="flex items-center gap-2 flex-1 min-w-0 overflow-x-auto max-md:[mask-image:linear-gradient(to_right,#000_80%,transparent)]">
        {impaired.length === 0 ? (
          <span style={{ color: 'var(--color-text-tertiary)' }}>All sources reachable</span>
        ) : (
          impaired.map((s) => <SourceChip key={s.id} status={s} now={now} />)
        )}
      </div>
      {unread > 0 && (
        <button
          data-notifications-unread
          onClick={() => openDock('now')}
          className="flex items-center gap-1 px-2 py-0.5 rounded-full shrink-0 cursor-pointer"
          title={`${unread} unread notification${unread === 1 ? '' : 's'} — open the dock`}
          style={{
            color: 'var(--color-text)',
            background: 'color-mix(in srgb, var(--color-accent) 12%, transparent)',
            border: '1px solid color-mix(in srgb, var(--color-accent) 30%, transparent)',
          }}
        >
          <BellDot size={11} />
          <span>{unread > 99 ? '99+' : unread}</span>
        </button>
      )}
      {pendingCount !== null && (
        <button
          data-approvals-count
          onClick={() => openDock('approvals')}
          className="flex items-center gap-1 px-2 py-0.5 rounded-full shrink-0 cursor-pointer"
          title={`${pendingCount} pending approval${pendingCount === 1 ? '' : 's'} — open the dock`}
          style={{
            color: pendingCount > 0 ? 'var(--color-text)' : 'var(--color-text-secondary)',
            background: pendingCount > 0 ? 'color-mix(in srgb, var(--color-error) 12%, transparent)' : 'transparent',
            border: `1px solid ${pendingCount > 0 ? 'color-mix(in srgb, var(--color-error) 30%, transparent)' : 'var(--color-border)'}`,
          }}
        >
          <Bell size={11} />
          <span>{pendingCount > 99 ? '99+' : pendingCount}</span>
        </button>
      )}
      {/* The open dock shows the large avatar on wide screens; on a phone the dock is an overlay, so the ribbon keeps its own. */}
      <div data-ribbon-avatar className={`shrink-0 flex items-center${dockOpen ? ' md:hidden' : ''}`}>
        <AvatarOrb size={phoneBuild() ? 'medium' : 'small'} />
      </div>
      <button
        data-ribbon-dock
        onClick={toggleSystemPanel}
        aria-label={dockOpen ? 'Collapse dock' : 'Open dock'}
        className="md:hidden shrink-0 flex items-center justify-center rounded-lg cursor-pointer"
        style={{ color: 'var(--color-text-secondary)' }}
      >
        {dockOpen ? <PanelRightClose size={20} /> : <PanelRightOpen size={20} />}
      </button>
    </div>
  );
}
