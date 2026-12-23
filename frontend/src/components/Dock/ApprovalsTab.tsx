import { useEffect, useRef, useState } from 'react';
import { CheckCircle, ChevronDown, ChevronUp, Clock, XCircle } from 'lucide-react';
import { inShell, notifyWhenAway } from '../../lib/answer-notify';
import { approveAction, denyAction } from '../../lib/api';
import type { PendingApproval } from '../../lib/api';
import { registry, useSource } from '../../lib/sources';
import { useAppStore } from '../../lib/store';
import { approvalsOverTalk } from '../../lib/ownerGate';
import { SurfaceFrame } from '../SurfaceFrame';

const TIER_STYLES: Record<string, { label: string; color: string; bg: string }> = {
  trivial: { label: 'Trivial', color: 'var(--color-text-secondary)', bg: 'color-mix(in srgb, var(--color-text-secondary) 10%, transparent)' },
  low:     { label: 'Low',     color: '#3b82f6',                    bg: 'rgba(59,130,246,0.12)' },
  medium:  { label: 'Medium',  color: 'var(--color-warning)',       bg: 'color-mix(in srgb, var(--color-warning) 12%, transparent)' },
  high:    { label: 'High',    color: 'var(--color-error)',         bg: 'color-mix(in srgb, var(--color-error) 12%, transparent)' },
};

export function timeAgo(iso: string, now: number = Date.now()): string {
  const m = Math.floor((now - new Date(iso).getTime()) / 60000);
  if (m < 1) return 'just now';
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

export const APPROVALS_EMPTY = 'A tool call that needs sign-off puts a row here.';

/** The pending list the shared `approvals` poll brought back. */
export function usePendingApprovals(): PendingApproval[] {
  const status = useSource('approvals');
  return Array.isArray(status.data) ? (status.data as PendingApproval[]) : [];
}

/**
 * Browser build only: the shell keeps its own behaviour, and the owner web build already gets
 * "Approval needed" from talkLive over the Talk socket. The body is fixed: the description can
 * hold a shell command or a path, which an OS notification would show on a lock screen.
 */
export async function notifyApprovalWaiting(streaming: boolean): Promise<void> {
  if (!streaming || inShell() || approvalsOverTalk()) return;
  await notifyWhenAway('Approval needed', 'An action is waiting for your approval', 'pronis-approval');
}

/** Marks the rows as seen; a fresh one during a chat opens the dock and notifies once per batch. */
export function onFreshApprovals(
  pending: PendingApproval[],
  seen: Set<string>,
  streaming: boolean,
  openDock: (tab: 'approvals') => void,
): void {
  const fresh = pending.filter((a) => !seen.has(a.id));
  fresh.forEach((a) => seen.add(a.id));
  if (streaming && fresh.length) {
    openDock('approvals');
    void notifyApprovalWaiting(streaming);
  }
}

/**
 * A chat run that asks for an approval waits on the card, and the dock may be
 * collapsed or on another tab: while a chat streams, poll the queue every 2s
 * (the shared probe runs every 10s) and open the approvals tab when a new row
 * shows up, so the staff member sees what the run is waiting for.
 */
export function useApprovalCardDuringChat(streaming: boolean): void {
  const pending = usePendingApprovals();
  const openDock = useAppStore((s) => s.openDock);
  const seen = useRef(new Set<string>());
  useEffect(() => {
    if (!streaming) return;
    const id = setInterval(() => void registry.refresh('approvals'), 2000);
    return () => clearInterval(id);
  }, [streaming]);
  useEffect(() => {
    onFreshApprovals(pending, seen.current, streaming, openDock);
  }, [pending, streaming, openDock]);
}

function ApprovalRow({ action, last }: { action: PendingApproval; last: boolean }) {
  const recordDecision = useAppStore((s) => s.recordApprovalDecision);
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const tier = TIER_STYLES[action.tier] ?? TIER_STYLES.medium;
  const hasPayload = Object.keys(action.payload ?? {}).length > 0;

  const decide = async (decision: 'approved' | 'denied') => {
    setBusy(true);
    try {
      if (approvalsOverTalk()) {
        // The row is the main engine's, relayed by the Talk socket: answered there, as the Talk card is.
        const { answerApproval } = await import('../../lib/talkLive');
        if (!answerApproval(action.id, decision === 'approved' ? 'approve' : 'deny')) throw new Error('Talk is not connected');
      } else {
        await (decision === 'approved' ? approveAction(action.id) : denyAction(action.id));
      }
      recordDecision(action, decision);
      // Re-probe so every consumer of the list — ribbon count included — drops the row now.
      await registry.refresh('approvals');
    } finally {
      setBusy(false);
    }
  };

  return (
    <li data-approval={action.id} className="py-3" style={{ borderBottom: last ? 'none' : '1px solid var(--color-border)' }}>
      <div className="flex items-center justify-between mb-1.5">
        <span className="text-[11px] font-mono font-semibold" style={{ color: 'var(--color-accent)' }}>
          {action.action_type}
        </span>
        <div className="flex items-center gap-2">
          <span
            className="text-[10px] font-semibold uppercase tracking-wider px-1.5 py-0.5 rounded"
            style={{ background: tier.bg, color: tier.color }}
          >
            {tier.label}
          </span>
          <span className="text-[10px] flex items-center gap-0.5" style={{ color: 'var(--color-text-secondary)' }}>
            <Clock size={9} />
            {timeAgo(action.created_at)}
          </span>
        </div>
      </div>
      <p className="text-[13px] mb-2.5 leading-snug break-words" style={{ color: 'var(--color-text)' }}>
        {action.description}
      </p>
      {hasPayload && (
        <button
          className="flex items-center gap-1 text-[11px] mb-2 cursor-pointer"
          style={{ color: 'var(--color-text-secondary)' }}
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
          {expanded ? 'Hide details' : 'View details'}
        </button>
      )}
      {expanded && (
        <pre
          className="text-[10px] rounded-lg p-2.5 mb-2.5 overflow-x-auto"
          style={{
            background: 'var(--color-bg-tertiary)',
            color: 'var(--color-text-secondary)',
            fontFamily: 'monospace',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-all',
            lineHeight: '1.5',
          }}
        >
          {JSON.stringify(action.payload, null, 2)}
        </pre>
      )}
      <div className="flex gap-2">
        <button
          onClick={() => decide('approved')}
          disabled={busy}
          className="flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-xs font-semibold transition-opacity cursor-pointer disabled:opacity-40"
          style={{
            background: 'color-mix(in srgb, var(--color-success) 12%, transparent)',
            color: 'var(--color-success)',
            border: '1px solid color-mix(in srgb, var(--color-success) 22%, transparent)',
          }}
        >
          <CheckCircle size={12} />
          Approve
        </button>
        <button
          onClick={() => decide('denied')}
          disabled={busy}
          className="flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-xs font-semibold transition-opacity cursor-pointer disabled:opacity-40"
          style={{
            background: 'color-mix(in srgb, var(--color-error) 12%, transparent)',
            color: 'var(--color-error)',
            border: '1px solid color-mix(in srgb, var(--color-error) 22%, transparent)',
          }}
        >
          <XCircle size={12} />
          Deny
        </button>
      </div>
    </li>
  );
}

/** The pending queue, one row per action. `maxHeight` caps the dock's slice; the cockpit passes none. */
export function ApprovalList({ actions, maxHeight }: { actions: PendingApproval[]; maxHeight?: number }) {
  return (
    <ul data-approval-list className="overflow-y-auto" style={maxHeight ? { maxHeight } : undefined}>
      {actions.map((a, i) => (
        <ApprovalRow key={a.id} action={a} last={i === actions.length - 1} />
      ))}
    </ul>
  );
}

/** The dock's live slice: what is waiting for a decision right now. */
export function ApprovalsTab() {
  const pending = usePendingApprovals();
  return (
    <SurfaceFrame source="approvals" title={pending.length ? `Approvals · ${pending.length} pending` : 'Approvals'} empty={APPROVALS_EMPTY}>
      <ApprovalList actions={pending} maxHeight={480} />
    </SurfaceFrame>
  );
}
