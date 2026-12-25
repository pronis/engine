import { isTauri } from './api';
import { useAppStore } from './store';
import type { Lang } from './guestGuide';

export const CLOSE_ASK: Record<Lang, { text: string; close: string; stay: string }> = {
  en: {
    text: 'An answer is in progress. If you close the app now, it stops.',
    close: 'Close',
    stay: 'Keep open',
  },
  fr: {
    text: 'Une réponse est en cours. Si vous fermez l’application maintenant, elle s’arrête.',
    close: 'Fermer',
    stay: 'Garder ouverte',
  },
};

/** Desktop only: the app's own engine answers, and quitting stops it. The web and Android builds
 * are not isTauri(), and their answers run on a host that outlives the page. */
export const closeNeedsAsk = (): boolean => isTauri() && useAppStore.getState().streamState.isStreaming;

interface CloseEvent { preventDefault(): void }
export interface CloseWindow {
  onCloseRequested(handler: (e: CloseEvent) => void | Promise<void>): Promise<() => void>;
}

/** Holds the close back and asks, read at the moment of the close so a finished answer closes freely. */
export function watchClose(win: CloseWindow, ask: () => void): Promise<() => void> {
  return win.onCloseRequested((e) => {
    if (!closeNeedsAsk()) return;
    e.preventDefault();
    ask();
  });
}
