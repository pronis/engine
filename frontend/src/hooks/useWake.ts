import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';

// The spotter is hai-voice's `web/` copy in public/wake/, served as plain files:
// it finds its own worker and wasm beside itself, so it is imported at runtime, never bundled.
export type WakeState = 'off' | 'loading' | 'armed' | 'awake' | 'error';
export interface WakeStatus { state: WakeState; detail: string }
interface WakeHandle { arm(): Promise<void>; disarm(): void; release(): void; setQuiet(s: number): void }
type WakeModule = { createWake(o: {
  onWake: () => boolean | void;
  onQuiet: () => void;
  report: (state: WakeState, detail?: string) => void;
}): WakeHandle };

export const QUIET_CHOICES = [2, 3, 4, 6, 8];
export const DEFAULT_QUIET_S = 4;

export function wakeLine({ state, detail }: WakeStatus): string {
  if (state === 'error') return detail;
  if (state === 'loading') return 'Loading the wake word...';
  if (state === 'armed' || state === 'awake') return "Listening for 'hey jarvis'.";
  return 'Listening starts on the chat page.';
}

const loadWake = (): Promise<WakeModule> =>
  import(/* @vite-ignore */ new URL('wake/wake.js', document.baseURI).href);

let status: WakeStatus = { state: 'off', detail: '' };
const listeners = new Set<() => void>();
function setStatus(state: WakeState, detail = '') {
  // The page unmounting disarms (off); that must not hide the error that explains why nothing listens.
  if (state === 'off' && status.state === 'error') return;
  status = { state, detail };
  listeners.forEach((l) => l());
}

/** Wake state for Settings, which reads it while the chat page is not mounted. */
export function useWakeStatus(): WakeStatus {
  return useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l); }; }, () => status, () => status);
}

/** Imperative core of the hook: loads, arms, and hands back a way to retune, release and stop. */
export function driveWake(
  load: () => Promise<WakeModule>,
  opts: { quietS: number; onWake: () => boolean | void; onQuiet: () => void; report: (s: WakeState, d?: string) => void },
) {
  let wake: WakeHandle | null = null;
  let gone = false;
  let quietS = opts.quietS;
  load()
    .then(async (m) => {
      if (gone) return;
      wake = m.createWake({ onWake: opts.onWake, onQuiet: opts.onQuiet, report: opts.report });
      wake.setQuiet(quietS);
      await wake.arm();
      if (gone) wake.disarm();
    })
    .catch((err) => opts.report('error', `Wake word: ${err instanceof Error ? err.message : String(err)}`));
  return {
    setQuiet(s: number) { quietS = s; wake?.setQuiet(s); },
    release() { wake?.release(); },
    stop() { gone = true; wake?.disarm(); },
  };
}

/** What "hey jarvis" and the quiet that follows do to the page's recorder. Only a recording the wake started is ended by quiet. */
export function wakeRecorder(r: { canStart: () => boolean; start: () => void; stop: () => void }) {
  let woken = false;
  return {
    onWake(): boolean {
      if (!r.canStart()) return false;
      woken = true;
      r.start();
      return true;
    },
    onQuiet() {
      if (!woken) return;
      woken = false;
      r.stop();
    },
    /** A recording ended by hand: quiet no longer has anything to stop. */
    ended() { woken = false; },
  };
}

export function useWake(opts: {
  enabled: boolean;
  quietS: number;
  onWake: () => boolean | void;
  onQuiet: () => void;
}) {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden');
  const cb = useRef(opts);
  cb.current = opts;
  const driver = useRef<ReturnType<typeof driveWake> | null>(null);
  const armed = opts.enabled && visible;

  useEffect(() => {
    const on = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', on);
    return () => document.removeEventListener('visibilitychange', on);
  }, []);

  useEffect(() => {
    if (!armed) return;
    const d = driveWake(loadWake, {
      quietS: cb.current.quietS,
      onWake: () => cb.current.onWake(),
      onQuiet: () => cb.current.onQuiet(),
      report: setStatus,
    });
    driver.current = d;
    return () => { d.stop(); driver.current = null; };
  }, [armed]);

  useEffect(() => { driver.current?.setQuiet(opts.quietS); }, [opts.quietS]);

  const release = useCallback(() => driver.current?.release(), []);
  return { release, status: useWakeStatus() };
}
