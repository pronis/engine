import { useCallback, useEffect, useState } from 'react';
import { X } from 'lucide-react';
import {
  fetchRememberedFacts,
  forgetAllFacts,
  forgetFact,
  setMemoryEnabled,
  type RememberedFact,
} from '../lib/api';

/** Settings → Memory in the guest desktop app: the switch for long-term memory and
 * the facts it keeps, each deletable. The facts live only in this computer's engine. */
export function RememberedFactsView({
  enabled,
  facts,
  busy,
  error,
  onToggle,
  onForget,
  onClear,
}: {
  enabled: boolean;
  facts: RememberedFact[];
  busy: boolean;
  error: string | null;
  onToggle: () => void;
  onForget: (fact: RememberedFact) => void;
  onClear: () => void;
}) {
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="min-w-0 flex-[1_1_9rem]">
          <div className="text-sm" style={{ color: 'var(--color-text)' }}>Remember things about me</div>
          <div className="text-xs mt-0.5 break-words" style={{ color: 'var(--color-text-tertiary)' }}>
            When you ask it to remember something ("remember that…"), the assistant keeps it on this computer only and uses it in later chats. Changing this restarts the assistant.
          </div>
        </div>
        <button
          role="switch"
          aria-checked={enabled}
          aria-label="Remember things about me"
          disabled={busy}
          onClick={onToggle}
          className="relative w-11 h-6 rounded-full transition-colors cursor-pointer disabled:opacity-50"
          style={{ background: enabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
        >
          <span
            className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
            style={{ transform: enabled ? 'translateX(20px)' : 'translateX(0)', boxShadow: '0 1px 3px rgba(0,0,0,0.2)' }}
          />
        </button>
      </div>
      <div className="py-3">
        <div className="text-sm mb-2" style={{ color: 'var(--color-text)' }}>What it remembers</div>
        {error && (
          <div className="text-xs mb-2" role="alert" style={{ color: 'var(--color-error, #dc2626)' }}>{error}</div>
        )}
        {facts.length === 0 ? (
          <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Nothing remembered yet.</div>
        ) : (
          <>
            <ul className="flex flex-col gap-1">
              {facts.map((fact) => (
                <li key={`${fact.index}:${fact.text}`} className="flex items-start gap-2 text-sm rounded-lg px-2 py-1.5" style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)' }}>
                  <span className="min-w-0 flex-1 break-words">{fact.text}</span>
                  <button
                    aria-label={`Forget: ${fact.text}`}
                    title="Forget this"
                    disabled={busy}
                    onClick={() => onForget(fact)}
                    className="shrink-0 p-1 rounded cursor-pointer disabled:opacity-50"
                    style={{ color: 'var(--color-text-tertiary)' }}
                  >
                    <X size={14} />
                  </button>
                </li>
              ))}
            </ul>
            <button
              disabled={busy}
              onClick={onClear}
              className="mt-3 text-xs px-3 py-1.5 rounded-lg cursor-pointer disabled:opacity-50"
              style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            >
              Forget everything
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export function RememberedFactsSection() {
  const [enabled, setEnabled] = useState(false);
  const [facts, setFacts] = useState<RememberedFact[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const got = await fetchRememberedFacts();
      setEnabled(got.enabled);
      setFacts(got.facts);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const act = async (run: () => Promise<unknown>, reload = true) => {
    setBusy(true);
    try {
      await run();
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    if (reload) await load();
    setBusy(false);
  };

  return (
    <RememberedFactsView
      enabled={enabled}
      facts={facts}
      busy={busy}
      error={error}
      onToggle={() => {
        const next = !enabled;
        // The engine restarts on the change, so the list is not reloaded from it now.
        void act(async () => { await setMemoryEnabled(next); setEnabled(next); }, false);
      }}
      onForget={(fact) => { void act(() => forgetFact(fact)); }}
      onClear={() => {
        if (window.confirm('Forget everything the assistant remembers about you?')) {
          void act(() => forgetAllFacts());
        }
      }}
    />
  );
}
