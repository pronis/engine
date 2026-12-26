import type { Media, MediaEntry } from '../lib/media';

const line = (label: string, e?: MediaEntry) =>
  e ? <span key={label}>{label}: {e.model} ({e.running ? 'running' : 'not loaded'})</span> : null;

/** The picker's footer: which models make pictures and videos, from the door's listing. */
export function MediaLines({ media }: { media: Media | null }) {
  const lines = [line('Pictures', media?.image), line('Videos', media?.video)].filter(Boolean);
  if (!lines.length) return null;
  return (
    <div
      data-media-lines
      className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-[11px]"
      style={{ borderTop: '1px solid var(--color-border)', color: 'var(--color-text-tertiary)' }}
    >
      {lines}
    </div>
  );
}
