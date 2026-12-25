import { useEffect, useState } from 'react';
import { isTauri } from '../../lib/api';
import { CLOSE_ASK, watchClose } from '../../lib/closeGuard';
import { savedLang, type Lang } from '../../lib/guestGuide';

export function CloseDialog({ lang, onClose, onStay }: { lang: Lang; onClose: () => void; onStay: () => void }) {
  const t = CLOSE_ASK[lang];
  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40" role="presentation">
      <div
        role="alertdialog"
        aria-modal="true"
        aria-label={t.text}
        className="max-w-sm rounded-lg p-5 shadow-xl"
        style={{ background: 'var(--color-bg)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
      >
        <p className="text-sm mb-4">{t.text}</p>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onStay} autoFocus className="px-3 py-1.5 text-sm rounded-md cursor-pointer" style={{ border: '1px solid var(--color-border)' }}>
            {t.stay}
          </button>
          <button type="button" onClick={onClose} className="px-3 py-1.5 text-sm rounded-md cursor-pointer" style={{ background: 'var(--color-error)', color: '#fff' }}>
            {t.close}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Closing the desktop window while an answer streams asks first (desktop build only). */
export function QuitGuard() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!isTauri()) return;
    let off: (() => void) | undefined;
    let gone = false;
    void import('@tauri-apps/api/window').then(({ getCurrentWindow }) =>
      watchClose(getCurrentWindow(), () => setOpen(true)).then((un) => (gone ? un() : (off = un))),
    );
    return () => {
      gone = true;
      off?.();
    };
  }, []);
  if (!open) return null;
  return (
    <CloseDialog
      lang={savedLang()}
      onStay={() => setOpen(false)}
      onClose={() => void import('@tauri-apps/api/window').then(({ getCurrentWindow }) => getCurrentWindow().destroy())}
    />
  );
}
