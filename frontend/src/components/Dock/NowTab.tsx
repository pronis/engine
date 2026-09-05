import { useAppStore } from '../../lib/store';
import { ACTIVITY_EMPTY, ActivityRows } from '../Cockpit/ActivityTab';
import { SurfaceFrame } from '../SurfaceFrame';

export const NOW_ROWS = 20;

/**
 * The live slice: the newest rows of the activity buffer, beside the chat.
 * Rows stay put when the agent stream drops; the frame's chip says so.
 */
export function NowTab() {
  const rows = useAppStore((s) => s.activity);
  const recent = rows.slice(-NOW_ROWS);
  return (
    <SurfaceFrame
      source="agents-ws"
      title="Now"
      empty={ACTIVITY_EMPTY}
      keep={
        recent.length > 0 ? (
          <ActivityRows rows={recent} />
        ) : (
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
            Nothing yet. {ACTIVITY_EMPTY}
          </p>
        )
      }
    />
  );
}
