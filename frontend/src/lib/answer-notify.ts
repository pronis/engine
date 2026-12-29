import { stripThinkTags } from './message-text';
import { isAndroidApp } from './androidUpdate';

export const ANSWER_READY_TITLE = 'Answer ready';
const BODY_MAX = 100;
/** The drawable and accent the Android shell tints its small notification icon with. */
export const ANDROID_SMALL_ICON = 'ic_stat_pronis';
export const ANDROID_LARGE_ICON = 'ic_face_large';
export const ANDROID_ACCENT = '#00E5CC';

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

export const inShell = () => typeof window !== 'undefined' && !!window.__TAURI_INTERNALS__;

const webNotifyAvailable = () =>
  typeof window !== 'undefined' && !inShell() && 'Notification' in window;

const ASKED_KEY = 'notify-permission-asked';

/** Browser build: ask once per browser, from a real user gesture (an accepted send); never from an effect. */
let asking = false;
export function askWebNotifyPermission(): void {
  if (asking || !webNotifyAvailable() || Notification.permission !== 'default') return;
  try {
    if (localStorage.getItem(ASKED_KEY)) return;
  } catch {
    // storage blocked: ask anyway, it just cannot be remembered
  }
  asking = true;
  Promise.resolve(Notification.requestPermission())
    .then(() => {
      try {
        localStorage.setItem(ASKED_KEY, '1');
      } catch {
        // see above
      }
    })
    .catch(() => {})
    .finally(() => {
      asking = false;
    });
}

/** Whether a notification could reach the person: yes, only after asking, or never. */
export async function notifyAllowed(): Promise<'granted' | 'ask' | 'denied'> {
  if (!inShell()) {
    if (!webNotifyAvailable()) return 'denied';
    return Notification.permission === 'default' ? 'ask' : Notification.permission;
  }
  try {
    const { isPermissionGranted } = await import('@tauri-apps/plugin-notification');
    return (await isPermissionGranted()) ? 'granted' : 'ask';
  } catch {
    return 'denied';
  }
}

/** Asks the browser or the system; call it from a click. */
export async function requestNotify(): Promise<boolean> {
  try {
    if (!inShell()) return (await Notification.requestPermission()) === 'granted';
    const { requestPermission } = await import('@tauri-apps/plugin-notification');
    return (await requestPermission()) === 'granted';
  } catch {
    return false;
  }
}

let titleFlagged = false;
/** Kept without permission too: iOS and denied tabs still see it. */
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

/**
 * Chrome on Android and installed PWAs refuse `new Notification`: the service worker shows it
 * there. A registration may exist while `controller` is still null (hard reload, first load).
 */
async function showWebNotification(title: string, body: string, tag: string): Promise<void> {
  try {
    const reg =
      typeof navigator !== 'undefined' ? await navigator.serviceWorker?.getRegistration() : undefined;
    if (reg?.active) {
      await reg.showNotification(title, { body, tag, renotify: true } as NotificationOptions);
      return;
    }
    const n = new Notification(title, { body, tag });
    n.onclick = () => {
      window.focus();
      n.close();
    };
  } catch {
    // a notification is a courtesy; never break the caller over it
  }
}

/** Hidden browser tab: a title flag always, a Web Notification when the user granted it. */
async function notifyInBrowser(title: string, body: string, tag: string): Promise<void> {
  if (typeof document === 'undefined' || document.visibilityState !== 'hidden') return;
  flagTabTitle();
  if (!webNotifyAvailable() || Notification.permission !== 'granted') return;
  await showWebNotification(title, body, tag);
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
export async function notifyWhenAway(
  title: string,
  body: string,
  tag: 'pronis-answer' | 'pronis-approval' = 'pronis-answer',
): Promise<void> {
  if (!body) return;
  if (!inShell()) return notifyInBrowser(title, body, tag);
  const away =
    document.visibilityState === 'hidden' ||
    (!import.meta.env.VITE_REMOTE_AGENT && !document.hasFocus());
  if (!away) return;
  try {
    const { isPermissionGranted, requestPermission, sendNotification } = await import(
      '@tauri-apps/plugin-notification'
    );
    if (!(await isPermissionGranted()) && (await requestPermission()) !== 'granted') return;
    // Android draws a default icon unless it names its own (res/drawable/ic_stat_pronis.xml); the
    // desktop plugin reads `icon` as a freedesktop icon name, so only the phone gets it.
    sendNotification(
      isAndroidApp() ? { title, body, icon: ANDROID_SMALL_ICON, iconColor: ANDROID_ACCENT, largeIcon: ANDROID_LARGE_ICON } : { title, body },
    );
  } catch {
    // a notification is a courtesy; never break the caller over it
  }
}

/** A finished chat answer while the app is in the background. */
export function notifyAnswerReady(answer: string): Promise<void> {
  return notifyWhenAway(ANSWER_READY_TITLE, previewText(answer));
}
