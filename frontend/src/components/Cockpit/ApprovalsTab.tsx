import { CheckCircle, XCircle } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import { SurfaceFrame } from '../SurfaceFrame';
import { APPROVALS_EMPTY, ApprovalList, timeAgo, usePendingApprovals } from '../Dock/ApprovalsTab';

/** The record: the whole pending queue with no height cap, then what was decided this session. */
export function ApprovalsTab() {
  const pending = usePendingApprovals();
  const history = useAppStore((s) => s.approvalHistory);

  return (
    <div className="flex flex-col gap-4">
      <SurfaceFrame source="approvals" title={pending.length ? `Pending · ${pending.length}` : 'Pending'} empty={APPROVALS_EMPTY}>
        <ApprovalList actions={pending} />
      </SurfaceFrame>

      <section
        data-approval-history
        className="flex flex-col gap-3 rounded-xl p-4"
        style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
      >
        <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
          Decided this session
        </h2>
        {history.length === 0 ? (
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
            Nothing yet. Approving or denying a request puts it here.
          </p>
        ) : (
          <ul className="flex flex-col">
            {history.map((h, i) => (
              <li
                key={`${h.action.id}-${h.decidedAt}`}
                className="flex items-center gap-3 py-2 text-sm"
                style={{ borderBottom: i < history.length - 1 ? '1px solid var(--color-border)' : 'none' }}
              >
                {h.decision === 'approved' ? (
                  <CheckCircle size={14} style={{ color: 'var(--color-success)' }} />
                ) : (
                  <XCircle size={14} style={{ color: 'var(--color-error)' }} />
                )}
                <span className="text-[11px] font-mono font-semibold shrink-0" style={{ color: 'var(--color-accent)' }}>
                  {h.action.action_type}
                </span>
                <span className="flex-1 min-w-0 truncate" style={{ color: 'var(--color-text)' }}>
                  {h.action.description}
                </span>
                <span className="text-xs shrink-0" style={{ color: 'var(--color-text-secondary)' }}>
                  {h.decision} {timeAgo(new Date(h.decidedAt).toISOString())}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
