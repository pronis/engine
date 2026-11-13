import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ThumbsDown } from 'lucide-react';
import { savedLang, type Lang } from '../lib/guestGuide';
import { NOTE_MAX, fetchOwner, reviewDoor, reviewText, shareChat } from '../lib/reviews';
import type { ChatMessage, Conversation } from '../types';

/** The guest build's door and the owner's name, once known; door stays null outside a guest build. */
export function useReviewContext(): { door: string | null; owner: string; lang: Lang } {
  const [door, setDoor] = useState<string | null>(null);
  const [owner, setOwner] = useState('');
  useEffect(() => {
    let live = true;
    void reviewDoor().then(async (d) => {
      if (!live || !d) return;
      setDoor(d);
      const name = await fetchOwner(d);
      if (live) setOwner(name);
    });
    return () => {
      live = false;
    };
  }, []);
  return { door, owner, lang: savedLang() };
}

export function ShareChatDialog({
  lang,
  owner,
  onConfirm,
  onCancel,
}: {
  lang: Lang;
  owner: string;
  onConfirm: (note: string) => void;
  onCancel: () => void;
}) {
  const t = reviewText(lang, owner);
  const [note, setNote] = useState('');
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center"
      style={{ backdropFilter: 'blur(8px)', background: 'rgba(0,0,0,0.4)' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-chat-title"
        className="w-full max-w-md mx-4 p-6 overflow-y-auto"
        style={{
          maxHeight: '90vh',
          background: 'var(--color-bg)',
          borderRadius: 16,
          boxShadow: '0 24px 80px rgba(0,0,0,0.25)',
          border: '1px solid var(--color-border)',
        }}
      >
        <h2 id="share-chat-title" className="text-base font-semibold mb-3" style={{ color: 'var(--color-text)' }}>
          {t.title}
        </h2>
        {/* the note is what the friend came to write; the privacy terms follow it */}
        <label className="block text-sm mb-4" style={{ color: 'var(--color-text)' }}>
          {t.noteLabel}
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={NOTE_MAX}
            rows={3}
            autoFocus
            className="w-full mt-1.5 p-2 rounded-lg text-sm"
            style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
          />
        </label>
        <p className="text-xs mb-5" style={{ color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
          {t.body}
        </p>
        <div className="flex flex-wrap gap-2 justify-end">
          <button
            onClick={onCancel}
            className="px-4 py-2 rounded-lg text-sm cursor-pointer"
            style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
          >
            {t.cancel}
          </button>
          <button
            autoFocus
            onClick={() => onConfirm(note)}
            className="px-4 py-2 rounded-lg text-sm font-medium cursor-pointer"
            style={{ background: 'var(--color-accent)', border: '1px solid var(--color-accent)', color: 'white' }}
          >
            {t.send}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Thumbs-down under a finished answer; the caller shows it only in a guest build. Its dialog sends the whole chat. */
export function ReportAnswerButton({
  conversation,
  message,
  owner,
  lang,
}: {
  conversation: Conversation;
  message: ChatMessage;
  owner: string;
  lang: Lang;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const t = reviewText(lang, owner);
  const send = async (note: string) => {
    setAsking(false);
    setBusy(true);
    const out = await shareChat(conversation, note, message.id);
    setBusy(false);
    if (out === 'sent') toast.success(t.sent);
    else toast.error(out === 'limited' ? t.limited : t.unreachable);
  };
  return (
    <>
      <button
        disabled={busy}
        onClick={() => setAsking(true)}
        className="p-1 rounded opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100 transition-opacity cursor-pointer"
        style={{ color: 'var(--color-text-tertiary)' }}
        title={t.label}
        aria-label={t.label}
      >
        <ThumbsDown size={14} />
      </button>
      {asking && <ShareChatDialog lang={lang} owner={owner} onConfirm={(n) => void send(n)} onCancel={() => setAsking(false)} />}
    </>
  );
}
