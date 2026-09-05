import { useEffect, useState } from 'react';
import { useAppStore } from '../lib/store';
import { fetchManagedAgents } from '../lib/api';
import { useSource, useSourceRegistry } from '../lib/sources';
import { SourceChip } from './SurfaceFrame';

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
  const api = useSource('api');
  const statuses = useSourceRegistry();
  const [hasRunningAgent, setHasRunningAgent] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  // Downtime on the chips ticks even when no source changes.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (api.state === 'offline') {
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
  const impaired = statuses.filter((s) => s.state === 'offline' || s.state === 'absent');

  return (
    <div
      data-ribbon
      data-pulse={state}
      className="relative shrink-0 z-20 flex items-center gap-3 px-3 pr-14 h-9 text-xs"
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
      <span className="shrink-0 font-medium" style={{ color: 'var(--color-text-secondary)' }}>
        {config.label}
      </span>
      <div data-ribbon-chips className="flex items-center gap-2 flex-1 min-w-0 overflow-x-auto">
        {impaired.length === 0 ? (
          <span style={{ color: 'var(--color-text-tertiary)' }}>All sources reachable</span>
        ) : (
          impaired.map((s) => <SourceChip key={s.id} status={s} now={now} />)
        )}
      </div>
      {/* Reserved for the avatar orb. */}
      <div data-ribbon-avatar className="shrink-0 w-6 h-6" />
    </div>
  );
}
