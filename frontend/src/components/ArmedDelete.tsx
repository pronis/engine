import { useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';

/** A press arms the bin; only a press while armed deletes. Presses, not dblclick, so a phone's taps work. */
export function pressArmed(armed: boolean): { armed: boolean; fire: boolean } {
  return armed ? { armed: false, fire: true } : { armed: true, fire: false };
}

/** The bin for deleting a talk: the first press turns it red with "Delete" for three seconds, the second deletes. */
export function ArmedDelete({ label, title, disabledTitle, disabled = false, size, className, onDelete }: {
  label: string; title: string; disabledTitle: string; disabled?: boolean; size: number; className: string; onDelete: () => void;
}) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 3000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button
      data-armed-delete data-armed={armed || undefined} disabled={disabled}
      aria-label={armed ? 'Press again to delete' : label}
      title={disabled ? disabledTitle : armed ? 'Press again to delete' : title}
      onClick={(e) => {
        e.stopPropagation();
        const next = pressArmed(armed);
        setArmed(next.armed);
        if (next.fire) onDelete();
      }}
      className={`${className} flex items-center gap-1 rounded-lg text-xs cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed`}
      style={{ color: armed ? 'var(--color-error)' : 'var(--color-text-tertiary)', border: `1px solid ${armed ? 'var(--color-error)' : 'transparent'}` }}
    >
      <Trash2 size={size} />{armed && 'Delete'}
    </button>
  );
}
