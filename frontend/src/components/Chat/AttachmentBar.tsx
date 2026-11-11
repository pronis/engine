import { FileText, Image as ImageIcon, Mic, X } from 'lucide-react';
import type { Attachment } from '../../lib/attachments';

// The attached file above the input: its name, and a way to take it off.
export function AttachmentChip({
  attachment,
  onRemove,
  className = 'mb-2',
  onBubble = false,
}: {
  attachment: Pick<Attachment, 'name' | 'kind'> & Partial<Attachment>;
  /** Without it the chip only names the file (a sent message). */
  onRemove?: () => void;
  className?: string;
  /** Sits inside a user bubble: the accent colours would vanish on its accent fill. */
  onBubble?: boolean;
}) {
  const Icon = attachment.kind === 'recording' ? Mic : attachment.kind === 'picture' ? ImageIcon : FileText;
  return (
    <div
      data-attachment-chip={attachment.kind}
      className={`inline-flex items-center gap-1.5 ${className} px-2.5 py-1 rounded-full text-xs max-w-full`}
      style={
        onBubble
          ? {
              background: 'rgba(255,255,255,0.2)',
              border: '1px solid rgba(255,255,255,0.5)',
              color: 'var(--color-user-bubble-text)',
            }
          : {
              background: 'var(--color-accent-subtle)',
              border: '1px solid var(--color-accent)',
              color: 'var(--color-accent)',
            }
      }
    >
      <Icon size={12} className="shrink-0" />
      <span className="truncate">{attachment.name}</span>
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${attachment.name}`}
          className="shrink-0 cursor-pointer"
        >
          <X size={12} />
        </button>
      )}
    </div>
  );
}

// A line of progress under the input while a file is being read or transcribed.
export function AttachStatus({ status }: { status: string | null }) {
  if (!status) return null;
  return (
    <div
      data-attach-status
      role="status"
      className="mb-2 text-xs"
      style={{ color: 'var(--color-text-tertiary)' }}
    >
      {status}
    </div>
  );
}

// Shown under the box when the draft is longer than the limit. It informs and
// never blocks: the long text is still sent, and read section by section.
export function PasteHint({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div
      data-paste-hint
      className="mt-2 text-[11px] leading-snug"
      style={{ color: 'var(--color-text-tertiary)' }}
    >
      This is long: it will be read section by section and take a few minutes. Attaching the file
      with the paperclip works too.
    </div>
  );
}
