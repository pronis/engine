import { LEADERBOARD_ENABLED } from './supabase';
import { useSyncExternalStore } from 'react';
import type { ToasterProps } from 'sonner';
import type { NotificationInput } from './notifications';
import type { Lang } from './guestGuide';
import { isAndroidApp } from './androidUpdate';

/**
 * Guest mode: the desktop build was made for staff of one owner and starts on
 * his model (the Rust side decides, from two compile-time settings). The
 * frontend only hides what such a user was not told to set up. `null` is
 * "not asked yet", so nothing shows or hides on a guess.
 */
let guest: boolean | null = null;
const listeners = new Set<() => void>();

export function getGuestMode(): boolean | null {
  return guest;
}

export function setGuestMode(value: boolean): void {
  if (guest === value) return;
  guest = value;
  listeners.forEach((l) => l());
}

/** Ask the desktop shell once; anything but a clear "true" is not guest mode. */
export async function loadGuestMode(
  invoke: () => Promise<unknown>,
): Promise<void> {
  try {
    setGuestMode((await invoke()) === true);
  } catch {
    setGuestMode(false);
  }
}

export function useGuestMode(): boolean | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getGuestMode,
    getGuestMode,
  );
}

type BuildEnv = { VITE_REMOTE_AGENT?: string; VITE_GUEST_MODE?: string; VITE_UPDATES?: string };

/**
 * Outside the desktop shell: the phone app (VITE_REMOTE_AGENT) is the simplified staff app unless
 * built with VITE_GUEST_MODE=0, the owner's full one; the web build is the full one unless built
 * with VITE_GUEST_MODE=1, the owner's guest view (see ownerGuestView).
 */
export function remoteGuestMode(env: BuildEnv): boolean {
  return env.VITE_REMOTE_AGENT ? env.VITE_GUEST_MODE !== '0' : env.VITE_GUEST_MODE === '1';
}

/** A build published on GitHub for anyone: it carries no owner's Google app, door or model. */
const publicBuildEnv = (env: BuildEnv): boolean => env.VITE_UPDATES === 'github';

/**
 * The web page Pronis opens for its owner: the guest app's look and defaults, advanced pages on,
 * on the owner's own engine, so his own Google setup applies (no embedded Google app here).
 */
export function ownerGuestView(env: BuildEnv): boolean {
  return !env.VITE_REMOTE_AGENT && env.VITE_GUEST_MODE === '1';
}

/** Upstream's "Share your savings" pop-up: first visit only, never for a guest, and only in a build that carries the leaderboard key. */
export function shouldOpenOptIn(guestMode: boolean | null, seen: boolean, leaderboard: boolean = LEADERBOARD_ENABLED): boolean {
  return leaderboard && guestMode === false && !seen;
}

/** Sources whose "not configured" chips and offline notices a guest is not shown. */
export const GUEST_HIDDEN_SOURCES: readonly string[] = ['speech', 'gateway', 'agents-ws'];

/** The cards whose sign-in is Google's: one sign-in covers them all. */
export const GOOGLE_SIGN_IN_SOURCES: readonly string[] = ['gmail_imap', 'gmail', 'gdrive', 'gcalendar', 'gcontacts', 'google_tasks'];

/**
 * A Google card is one sign-in button when the engine carries a Google app (`hasGoogleClient`, from
 * `oauth_setup.has_credentials`), in any build, or in a guest build, which embeds the owner's app.
 */
export function usesGoogleSignIn(id: string, guestMode: boolean | null, env: BuildEnv = import.meta.env, hasGoogleClient = false): boolean {
  if (!GOOGLE_SIGN_IN_SOURCES.includes(id)) return false;
  // A public build embeds no Google app, so its friend-door guest mode gives no one-tap sign-in.
  return hasGoogleClient || (guestMode === true && !ownerGuestView(env) && !publicBuildEnv(env));
}

/** Offline notices wait for guest mode and a backend that has answered once, so nothing fires while the engine boots. */
export function sourceNoticesReady(guestMode: boolean | null, apiSeenOk: boolean): boolean {
  // the first probes answer 'offline' for the minutes the engine takes to start; that is not an outage
  return guestMode !== null && apiSeenOk;
}

/** A guest has no agents, approvals or cockpit pages, so the only news is that the app cannot reach its engine; advanced pages bring the rest back. */
export function guestNoticeHidden(input: NotificationInput, guestMode: boolean | null, showAdvanced: boolean): boolean {
  if (guestMode !== true || showAdvanced) return false;
  return !(input.source === 'source' && input.status.id === 'api');
}

/** A guest build has no TTS backend unless the owner lends one; the controls follow the health answer. */
export function speechControlsShown(guestMode: boolean | null, ttsAvailable: boolean | null): boolean {
  return guestMode !== true || ttsAvailable === true;
}

/** Every build checks for updates once guest mode is known: a guest build built with the
 * owner's endpoint has the updater plugin, one without has none and its check is ignored. */
export function updateCheckReady(guestMode: boolean | null): boolean {
  return guestMode !== null;
}

export type PickerTab = 'installed' | 'catalogue' | 'cloud';

/** A guest outside the desktop shell (the website, the phone app) answers on the host's models: it can
 * neither download one nor store a cloud key, so the picker shows only the host's list. */
export function modelPickerTabs(guestMode: boolean | null, tauri: boolean): PickerTab[] {
  return guestMode === true && !tauri ? ['installed'] : ['installed', 'catalogue', 'cloud'];
}

/** A guest's updates are the owner's to publish, so a guest gets no switch to turn them off. */
export function updaterToggleShown(guestMode: boolean | null): boolean {
  return guestMode !== true;
}

export function hiddenInGuestMode<T extends { id: string }>(
  items: readonly T[],
  guestMode: boolean | null,
): readonly T[] {
  return guestMode === true ? items.filter((i) => !GUEST_HIDDEN_SOURCES.includes(i.id)) : items;
}

/** Sidebar pages a guest has no use for; Settings → "Show advanced pages" brings them back. `/get-started` stays: for a guest it is the guide. */
export const GUEST_HIDDEN_PAGES: readonly string[] = ['/agents', '/cockpit'];

/** Pages a guest's phone cannot use at all: the door refuses a guest's engine every connector
 * sign-in and knowledge-base upload (`guest_engines.GUEST_WRITES`; the owner's own phone passes),
 * so advanced pages do not bring them back. */
export const PHONE_HIDDEN_PAGES: readonly string[] = ['/data-sources'];

export function visiblePages<T extends { path: string }>(
  items: readonly T[],
  guestMode: boolean | null,
  showAdvanced: boolean,
): readonly T[] {
  const shown = phoneBuild() && guestMode === true ? items.filter((i) => !PHONE_HIDDEN_PAGES.includes(i.path)) : items;
  return guestMode === true && !showAdvanced ? shown.filter((i) => !GUEST_HIDDEN_PAGES.includes(i.path)) : shown;
}

/** Below this CSS width (Tailwind's `md`) the sidebar and dock overlay the chat instead of sitting beside it. */
export const NARROW_MAX = 768;

export function isNarrow(width: number): boolean {
  return width < NARROW_MAX;
}

/** Panels start closed on a narrow screen whatever was saved; wide screens keep the saved choice. */
export function panelStartsOpen(width: number, saved = true): boolean {
  return !isNarrow(width) && saved;
}

/** A guest's status chips and messages skip the sources the guest build hides. */
export function sourceHiddenInGuest(id: string, guestMode: boolean | null): boolean {
  return guestMode === true && GUEST_HIDDEN_SOURCES.includes(id);
}

export function emptyChatHint(guestMode: boolean | null): string {
  return guestMode === true ? 'Ask anything.' : 'Ask anything. Your AI runs locally — private, fast, and always available.';
}

/**
 * A friend's app signs in with the owner's Google app, which in Testing mode lets in only the
 * addresses he listed; Google's "Access blocked" page never says who to ask, so the app does.
 */
export function googleTestUserNote(guestMode: boolean | null, env: BuildEnv, lang: Lang = 'en', web = false): string | null {
  if (!(guestMode === true && !ownerGuestView(env) && !publicBuildEnv(env))) return null;
  if (web) {
    // On the website the friend is already signed in with Google; the button connects their Google data.
    return lang === 'fr'
      ? 'L’assistant pourra alors lire votre Gmail, votre Agenda et votre Drive. Google peut avertir que l’application n’est pas vérifiée. La connexion dure 7 jours tant que l’application est en mode test chez Google.'
      : 'The assistant can then read your Gmail, Calendar and Drive. Google may warn that the app is unverified. The connection lasts 7 days while the app is in Google’s testing mode.';
  }
  return 'Google lets in only the addresses added by the person who shared this app with you. Send them your Google address first.';
}

/** The empty chat's Google button: on the website it connects Google data (the person is already signed in), elsewhere it signs in. */
export function googleSignInLabel(lang: Lang, web: boolean, waiting: boolean): string {
  if (waiting) return web && lang === 'fr' ? 'En attente de Google…' : 'Waiting for Google…';
  if (!web) return 'Sign in with Google';
  return lang === 'fr' ? 'Connecter Google' : 'Connect Google';
}

/** The Android build: one gate for everything that only makes sense on a phone. */
export const phoneBuild = (): boolean => !!import.meta.env.VITE_REMOTE_AGENT;

/**
 * The website (cocobrain.eu and any other): built like the phone app (VITE_REMOTE_AGENT) but opened
 * in a browser, so friends sign in with Google and Tailscale never comes up. Runtime rather than a
 * second build variable: the phone app and the website share one build recipe, and the phone's
 * Tauri webview is the one thing that tells them apart (isAndroidApp).
 */
export const webBuild = (): boolean => phoneBuild() && !isAndroidApp();

/** A phone or tablet with no mouse or hardware keyboard to expect: the website opened there counts, a desktop browser does not. */
export const touchOnly = (): boolean => window.matchMedia?.('(hover: none) and (pointer: coarse)').matches ?? false;

/** On the phone a toast at the bottom covers the composer: it sits under the 48 px top bar instead. */
export function toasterPlacement(phone: boolean): Pick<ToasterProps, 'position' | 'offset' | 'mobileOffset'> {
  if (!phone) return { position: 'bottom-right' };
  const below = { top: 56 };
  return { position: 'top-center', offset: below, mobileOffset: below };
}

/** The phone build's door serves no websocket, so the agent event stream is not opened there. */
export function agentStreamWanted(remoteBuild: boolean): boolean {
  return !remoteBuild;
}
