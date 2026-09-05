import { useState } from 'react';
import { Copy, Trash2 } from 'lucide-react';
import { ACTIVITY_KINDS } from '../../lib/activity';
import type { ActivityKind, ActivityRow } from '../../lib/activity';
import { useAppStore } from '../../lib/store';
import { SurfaceFrame } from '../SurfaceFrame';

export const ACTIVITY_EMPTY = 'A running agent, a tool call or a chat turn puts a row here.';

const STATUS_COLOR: Record<ActivityRow['status'], string> = {
  running: 'var(--color-accent)',
  success: 'var(--color-success)',
  error: 'var(--color-error)',
  warn: 'var(--color-warning)',
  info: 'var(--color-text-tertiary)',
};

export function formatTime(ts: number): string {
  return new Date(ts).toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function formatRow(row: ActivityRow): string {
  return `${formatTime(row.ts)} [${row.kind}] [${row.status}] ${row.label} ${row.detail}`.trimEnd();
}

/** The rows themselves, oldest first; shared by the dock's live slice and the cockpit's record. */
export function ActivityRows({ rows }: { rows: ActivityRow[] }) {
  return (
    <ol data-activity-rows className="flex flex-col font-mono text-xs leading-relaxed">
      {rows.map((row) => (
        <li key={row.id} data-activity-row={row.id} data-kind={row.kind} data-status={row.status} className="flex items-baseline gap-2 py-0.5 min-w-0">
          <span className="w-1.5 h-1.5 rounded-full shrink-0 self-center" style={{ background: STATUS_COLOR[row.status] }} title={row.status} />
          <span className="shrink-0" style={{ color: 'var(--color-text-tertiary)' }}>{formatTime(row.ts)}</span>
          <span className="shrink-0" style={{ color: 'var(--color-text-secondary)' }}>[{row.kind}]</span>
          <span className="shrink-0 font-medium" style={{ color: row.status === 'error' ? 'var(--color-error)' : 'var(--color-text)' }}>{row.label}</span>
          {row.detail && (
            <span className="truncate min-w-0" title={row.detail} style={{ color: 'var(--color-text-secondary)' }}>
              {row.detail}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}

/**
 * The record: every row in the buffer, filterable by kind. The frame answers
 * to the agent stream, but the rows are kept on screen whatever its state —
 * a dropped socket shows the chip above history, never instead of it.
 */
export function ActivityTab() {
  const rows = useAppStore((s) => s.activity);
  const clearActivity = useAppStore((s) => s.clearActivity);
  const [kind, setKind] = useState<ActivityKind | 'all'>('all');
  const shown = kind === 'all' ? rows : rows.filter((r) => r.kind === kind);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(shown.map(formatRow).join('\n'));
  };

  const button = 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer';
  const buttonStyle = { background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' };

  return (
    <SurfaceFrame
      source="agents-ws"
      title="Activity"
      empty={ACTIVITY_EMPTY}
      keep={
        <div data-activity className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1">
              {(['all', ...ACTIVITY_KINDS] as const).map((k) => {
                const isActive = k === kind;
                return (
                  <button
                    key={k}
                    data-activity-filter={k}
                    aria-pressed={isActive}
                    onClick={() => setKind(k)}
                    className="px-2 py-1 text-xs rounded-md cursor-pointer"
                    style={{
                      color: isActive ? 'var(--color-text)' : 'var(--color-text-secondary)',
                      fontWeight: isActive ? 500 : 400,
                      background: isActive ? 'var(--color-bg-tertiary)' : 'transparent',
                    }}
                  >
                    {k}
                  </button>
                );
              })}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
                {shown.length === rows.length ? `${rows.length} rows` : `${shown.length} of ${rows.length} rows`}
              </span>
              <button data-activity-copy onClick={handleCopy} className={button} style={buttonStyle}>
                <Copy size={12} /> Copy All
              </button>
              <button data-activity-clear onClick={clearActivity} className={button} style={buttonStyle}>
                <Trash2 size={12} /> Clear
              </button>
            </div>
          </div>
          {shown.length > 0 ? (
            <ActivityRows rows={shown} />
          ) : (
            <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
              {rows.length > 0 ? `No ${kind} rows yet.` : `Nothing yet. ${ACTIVITY_EMPTY}`}
            </p>
          )}
        </div>
      }
    />
  );
}
