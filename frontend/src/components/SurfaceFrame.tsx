import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { sourceHiddenInGuest, useGuestMode } from '../lib/guest';
import { durationSince, startingText, useSource } from '../lib/sources';
import type { SourceStatus } from '../lib/sources';

const STATE_COLOR: Record<SourceStatus['state'], string> = {
  ok: 'var(--color-success)',
  empty: 'var(--color-text-tertiary)',
  offline: 'var(--color-error)',
  absent: 'var(--color-warning)',
  starting: 'var(--color-text-tertiary)',
};

/** The chip a non-ok source shows: who, what, for how long, where to fix it. */
export function SourceChip({ status, now }: { status: SourceStatus; now?: number }) {
  const { state } = status;
  return (
    <span
      data-source-chip={status.id}
      data-state={state}
      className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-xs whitespace-nowrap shrink-0 max-w-full min-w-0"
      style={{
        color: 'var(--color-text)',
        background: `color-mix(in srgb, ${STATE_COLOR[state]} 12%, transparent)`,
        border: `1px solid color-mix(in srgb, ${STATE_COLOR[state]} 30%, transparent)`,
      }}
    >
      <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: STATE_COLOR[state] }} />
      <span>{status.label}</span>
      <span
        className="truncate min-w-0 max-w-[16rem] max-md:hidden"
        title={status.detail}
        style={{ color: 'var(--color-text-secondary)' }}
      >
        {state === 'starting' ? startingText() : state === 'absent' ? 'not configured' : state === 'offline' ? (status.detail ?? 'unreachable') : state}
      </span>
      {state === 'offline' && <span className="max-md:hidden" style={{ color: 'var(--color-text-tertiary)' }}>{durationSince(status.since, now)}</span>}
      {state === 'absent' && status.detail && (
        <span className="truncate max-w-[16rem] max-md:hidden" style={{ color: 'var(--color-text-tertiary)' }}>
          needs {status.detail}
        </span>
      )}
      {status.fix && state !== 'ok' && state !== 'empty' && (
        <Link to={status.fix} className="underline" style={{ color: 'var(--color-accent)' }}>
          fix
        </Link>
      )}
    </span>
  );
}

interface SurfaceFrameProps {
  source: string;
  title: string;
  /** the one sentence saying what would put something here */
  empty: string;
  children?: ReactNode;
  /** rendered in every state — history a disconnect must not clear */
  keep?: ReactNode;
  /** a surface whose source is not in the registry (an authored page: its own file) reports its state here */
  status?: SourceStatus;
}

/**
 * Every surface renders inside this. The title row is always there; the
 * children only on `ok`; otherwise the honest placeholder for the state.
 */
export function SurfaceFrame({ source, title, empty, children, keep, status: given }: SurfaceFrameProps) {
  const live = useSource(source);
  const status = given ?? live;
  const quiet = sourceHiddenInGuest(source, useGuestMode());
  return (
    <section
      data-surface={source}
      data-state={status.state}
      className="flex flex-col gap-3 rounded-xl p-4"
      style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
    >
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
          {title}
        </h2>
        {!quiet && status.state !== 'ok' && <SourceChip status={status} />}
      </header>
      {status.state === 'ok' && children}
      {!quiet && status.state === 'empty' && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          Nothing yet. {empty}
        </p>
      )}
      {!quiet && status.state === 'offline' && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          {status.label} is configured but unreachable right now.
        </p>
      )}
      {!quiet && status.state === 'starting' && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          {startingText()}
        </p>
      )}
      {!quiet && status.state === 'absent' && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          {status.label} is not configured in this install.
        </p>
      )}
      {keep}
    </section>
  );
}
