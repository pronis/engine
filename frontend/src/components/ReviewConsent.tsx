import { useEffect, useState } from 'react';
import { useAppStore } from '../lib/store';
import type { Lang } from '../lib/guestGuide';
import {
  fetchOwner,
  reviewDoor,
  reviewLang,
  reviewText,
  setShareReviews,
  toggleShareReviews,
} from '../lib/reviews';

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
  return { door, owner, lang: reviewLang() };
}

export function ReviewConsentDialog({
  lang,
  owner,
  onAnswer,
  onClose,
}: {
  lang: Lang;
  owner: string;
  onAnswer: (share: boolean) => void;
  /** Closing without choosing leaves the question unanswered. */
  onClose: () => void;
}) {
  const t = reviewText(lang, owner);
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center"
      style={{ backdropFilter: 'blur(8px)', background: 'rgba(0,0,0,0.4)' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-consent-title"
        className="w-full max-w-md mx-4 p-6 overflow-y-auto"
        style={{
          maxHeight: '90vh',
          background: 'var(--color-bg)',
          borderRadius: 16,
          boxShadow: '0 24px 80px rgba(0,0,0,0.25)',
          border: '1px solid var(--color-border)',
        }}
      >
        <h2 id="review-consent-title" className="text-base font-semibold mb-3" style={{ color: 'var(--color-text)' }}>
          {t.title}
        </h2>
        <p className="text-sm mb-5" style={{ color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
          {t.body}
        </p>
        <div className="flex flex-wrap gap-2 justify-end">
          <button
            onClick={() => onAnswer(false)}
            className="px-4 py-2 rounded-lg text-sm cursor-pointer"
            style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
          >
            {t.decline}
          </button>
          <button
            autoFocus
            onClick={() => onAnswer(true)}
            className="px-4 py-2 rounded-lg text-sm font-medium cursor-pointer"
            style={{ background: 'var(--color-accent)', border: '1px solid var(--color-accent)', color: 'white' }}
          >
            {t.share}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Shown once, in a guest build, until the guest answers. */
export function ReviewConsentGate() {
  const { door, owner, lang } = useReviewContext();
  const mode = useAppStore((s) => s.settings.shareReviews);
  const [closed, setClosed] = useState(false);
  if (!door || mode !== 'unset' || closed) return null;
  return (
    <ReviewConsentDialog
      lang={lang}
      owner={owner}
      onAnswer={(share) => setShareReviews(share ? 'on' : 'off')}
      onClose={() => setClosed(true)}
    />
  );
}

export function ReviewsSetting({
  lang,
  owner,
  on,
  onToggle,
}: {
  lang: Lang;
  owner: string;
  on: boolean;
  onToggle: () => void;
}) {
  const t = reviewText(lang, owner);
  return (
    <div className="rounded-xl p-5" style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}>
      <div className="flex items-center justify-between gap-4 mb-2">
        <h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>{t.title}</h3>
        <button
          role="switch"
          aria-checked={on}
          aria-label={t.share}
          onClick={onToggle}
          className="relative w-11 h-6 rounded-full transition-colors cursor-pointer shrink-0"
          style={{ background: on ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
        >
          <span
            className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
            style={{ transform: on ? 'translateX(20px)' : 'translateX(0)', boxShadow: '0 1px 3px rgba(0,0,0,0.2)' }}
          />
        </button>
      </div>
      <p className="text-xs" style={{ color: 'var(--color-text-tertiary)', lineHeight: 1.5 }}>{t.body}</p>
    </div>
  );
}

/** Settings entry; absent outside a guest build. */
export function ReviewsSettingSection() {
  const { door, owner, lang } = useReviewContext();
  const mode = useAppStore((s) => s.settings.shareReviews);
  if (!door) return null;
  return <ReviewsSetting lang={lang} owner={owner} on={mode === 'on'} onToggle={toggleShareReviews} />;
}
