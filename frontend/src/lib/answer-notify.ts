import { stripThinkTags } from './message-text';

export const ANSWER_READY_TITLE = 'Answer ready';
const BODY_MAX = 100;

/** Rough plain text of a markdown answer: enough for a one-line preview, not a parser. */
export function previewText(markdown: string): string {
  const plain = stripThinkTags(markdown)
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, '')
    .replace(/[*_`~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return plain.length > BODY_MAX ? `${plain.slice(0, BODY_MAX).trimEnd()}…` : plain;
}

const inShell = () => typeof window !== 'undefined' && !!window.__TAURI_INTERNALS__;

const webNotifyAvailable = () =>
  typeof window !== 'undefined' && !inShell() && 'Notification' in window;

/** Browser build: ask once, from a user gesture (the first send); never from a background event. */
export function askWebNotifyPermission(): void {
  if (!webNotifyAvailable() || Notification.permission !== 'default') return;
  void Notification.requestPermission();
}

let titleFlagged = false;
function flagTabTitle(): void {
  if (titleFlagged) return;
  titleFlagged = true;
  document.title = `(1) ${document.title}`;
  const restore = () => {
    if (document.visibilityState !== 'visible') return;
    document.removeEventListener('visibilitychange', restore);
    document.title = document.title.replace(/^\(1\) /, '');
    titleFlagged = false;
  };
  document.addEventListener('visibilitychange', restore);
}

/** Hidden browser tab: Web Notification when the user granted it, plus a title flag either way. */
function notifyInBrowser(title: string, body: string): void {
  if (typeof document === 'undefined' || document.visibilityState !== 'hidden') return;
  flagTabTitle();
  if (!webNotifyAvailable() || Notification.permission !== 'granted') return;
  try {
    new Notification(title, { body });
  } catch {
    // a notification is a courtesy; never break the caller over it
  }
}

/**
 * One system notification while the app is in the background; silent in front.
 * The Android build runs with VITE_REMOTE_AGENT, so `isTauri()` is false there: test the shell
 * itself. Hidden is the background test on both; the desktop also counts an unfocused window,
 * Android's WebView often reports no focus while in front. Android suspends a backgrounded
 * WebView (see resume.ts), so this only fires while the process still runs: a foreground
 * service would be needed to notify reliably after that. shortcut: clicking does not focus the
 * window, the plugin's onAction is mobile-only.
 */
export async function notifyWhenAway(title: string, body: string): Promise<void> {
  if (!body) return;
  if (!inShell()) return notifyInBrowser(title, body);
  const away =
    document.visibilityState === 'hidden' ||
    (!import.meta.env.VITE_REMOTE_AGENT && !document.hasFocus());
  if (!away) return;
  try {
    const { isPermissionGranted, requestPermission, sendNotification } = await import(
      '@tauri-apps/plugin-notification'
    );
    if (!(await isPermissionGranted()) && (await requestPermission()) !== 'granted') return;
    sendNotification({ title, body });
  } catch {
    // a notification is a courtesy; never break the caller over it
  }
}

/** A finished chat answer while the app is in the background. */
export function notifyAnswerReady(answer: string): Promise<void> {
  return notifyWhenAway(ANSWER_READY_TITLE, previewText(answer));
}
