import type { SpeechState } from '../../hooks/useSpeech';
import type { SourceStatus } from '../../lib/sources';
import { SourceChip } from '../SurfaceFrame';

interface TranscriptPreviewProps {
  state: SpeechState;
  elapsedMs: number;
  /** microphone input level, 0..1 */
  level: number;
  /** partial transcript when a channel feeds one; empty otherwise */
  interim: string;
  error: string | null;
  source: SourceStatus;
  onDismiss?: () => void;
}

const DOTS = 5;

/** "0:07" */
export function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/**
 * The strip above the composer while voice input is in flight: level dots and
 * the elapsed counter while recording, a spinner while transcribing, the error
 * in its own words, or the speech source's chip when the backend is down. The
 * final text never renders here — it lands in the composer as editable text.
 * Nothing to say (idle, backend ok, no error) mounts nothing.
 */
export function TranscriptPreview({ state, elapsedMs, level, interim, error, source, onDismiss }: TranscriptPreviewProps) {
  const kind = error ? 'error' : state !== 'idle' ? state : source.state === 'offline' ? 'offline' : null;
  if (!kind) return null;
  const lit = Math.round(Math.min(1, level) * DOTS);
  return (
    <div
      data-transcript-preview={kind}
      className="flex items-center gap-2 px-3 py-1.5 mb-2 rounded-xl text-xs"
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        color: kind === 'error' ? 'var(--color-error)' : 'var(--color-text-secondary)',
      }}
    >
      {kind === 'recording' && (
        <>
          <span className="flex items-center gap-0.5" data-level-dots aria-hidden="true">
            {Array.from({ length: DOTS }, (_, i) => (
              <span
                key={i}
                className="w-1.5 h-1.5 rounded-full"
                style={{ background: i < lit ? 'var(--color-error)' : 'var(--color-text-tertiary)', opacity: i < lit ? 1 : 0.4 }}
              />
            ))}
          </span>
          <span className="truncate min-w-0 flex-1" style={{ color: interim ? 'var(--color-text)' : undefined }}>
            {interim || 'Listening…'}
          </span>
          <span className="font-mono tabular-nums" data-elapsed>
            {formatElapsed(elapsedMs)}
          </span>
        </>
      )}
      {kind === 'transcribing' && (
        <>
          <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="2" strokeDasharray="28" strokeDashoffset="10">
              <animateTransform attributeName="transform" type="rotate" from="0 8 8" to="360 8 8" dur="1s" repeatCount="indefinite" />
            </circle>
          </svg>
          <span className="flex-1">Transcribing…</span>
          <span className="font-mono tabular-nums" data-elapsed>
            {formatElapsed(elapsedMs)}
          </span>
        </>
      )}
      {kind === 'error' && (
        <>
          <span className="flex-1" data-transcript-error>
            {error}
          </span>
          {onDismiss && (
            <button type="button" onClick={onDismiss} className="cursor-pointer underline" style={{ color: 'var(--color-text-tertiary)' }}>
              dismiss
            </button>
          )}
        </>
      )}
      {kind === 'offline' && <SourceChip status={source} />}
    </div>
  );
}
