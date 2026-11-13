import { useEffect, useState } from 'react';
import { fetchQueue, busyLine, queueReason, queueTitle, type QueueBusy } from '../../lib/queue';
import type { Lang } from '../../lib/guestGuide';
import type { QueueInfo } from '../../types';

/** The wait in line, shown in place of the bare phase text. */
export function QueueCard({ queue, owner, lang }: { queue: QueueInfo; owner: string; lang: Lang }) {
  const reason = queueReason(queue, owner, lang);
  return (
    <div
      role="status"
      className="rounded-xl px-3 py-2 text-sm"
      style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
    >
      <div className="font-medium" style={{ color: 'var(--color-text)' }}>
        {queueTitle(queue.ahead, lang)}
      </div>
      {reason && (
        <div className="text-xs mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
          {reason}
        </div>
      )}
    </div>
  );
}

const POLL_MS = 10_000;

/** Polls the door's line while idle and the tab is visible; a calm static line when busy. */
export function BusyLine({
  door,
  model,
  active,
  owner,
  lang,
}: {
  door: string | null;
  model: string;
  active: boolean;
  owner: string;
  lang: Lang;
}) {
  const [busy, setBusy] = useState<QueueBusy | null>(null);
  useEffect(() => {
    if (!door || !model || !active) {
      setBusy(null);
      return;
    }
    let live = true;
    const poll = async () => {
      if (document.visibilityState !== 'visible') return;
      const b = await fetchQueue(door, model);
      if (live) setBusy(b);
    };
    void poll();
    const id = setInterval(() => void poll(), POLL_MS);
    return () => {
      live = false;
      clearInterval(id);
    };
  }, [door, model, active]);
  const text = busyLine(busy, owner, lang);
  if (!text) return null;
  return (
    <div role="status" className="text-xs px-1 pb-1.5" style={{ color: 'var(--color-text-tertiary)' }}>
      {text}
    </div>
  );
}
