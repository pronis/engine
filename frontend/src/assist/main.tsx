// The phone assistant's panel: what the long press opens over the app in front. Android's side is
// AssistSession.kt; it shares the app's origin, so the door, the sign-in, the settings and the
// chats are the app's own.
import '../lib/polyfills';
import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { useAppStore } from '../lib/store';
import { Assist } from './Assist';
import { bridge, type Shown } from './bridge';
import '../index.css';
import './assist.css';

declare global {
  interface Window { pronisAssist?: { show(how: Shown): void; hide(): void } }
}

/** Nothing is mounted while the panel is hidden: no microphone, no socket, no timer. */
function Panel() {
  const [shown, setShown] = useState<(Shown & { n: number }) | null>(null);
  const theme = useAppStore((s) => s.settings.theme);
  useEffect(() => {
    window.pronisAssist = {
      show: (how) => {
        // The app may have changed the settings or the door since the last opening.
        useAppStore.getState().readStorage();
        setShown((last) => ({ ...how, n: (last?.n ?? 0) + 1 }));
      },
      hide: () => setShown(null),
    };
    const android = bridge();
    if (android) android.ready();
    else window.pronisAssist.show({ locked: false, mic: true }); // a browser, for the checks
  }, []);
  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.documentElement.classList.toggle('light', theme === 'light');
  }, [theme]);
  return shown && <Assist key={shown.n} shown={shown} />;
}

createRoot(document.getElementById('root')!).render(<ErrorBoundary><Panel /></ErrorBoundary>);
