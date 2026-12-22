import { savedLang, type Lang } from './guestGuide';
import { webBuild } from './guest';

const STAMP = 'pronis-signin-redirect';
const WINDOW_MS = 60_000;
// Same-origin paths oauth2-proxy guards in front of the door (Caddy routes).
const DOOR_PATH = /^\/(agent\/|reviews|queue)/;

const ENDED: Record<Lang, string> = {
  en: 'Your sign-in ended. Reload the page to sign in again.',
  fr: 'Votre connexion a pris fin. Rechargez la page pour vous reconnecter.',
};

type Deps = { web: () => boolean; lang: () => Lang; now: () => number; go: (url: string) => void };

const live: Deps = {
  web: webBuild,
  lang: savedLang,
  now: Date.now,
  go: (url) => window.location.assign(url),
};

function toUrl(input: RequestInfo | URL): URL | null {
  try {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    return new URL(raw, window.location.href);
  } catch {
    return null;
  }
}

/**
 * On the website an expired Google session makes oauth2-proxy answer a door call with its HTML
 * 401/403 page, which the app would read as "not on the guest list". The door's own refusals are
 * JSON, so an HTML refusal means the session ended: send the whole page to sign in once; a second
 * one within a minute means signing in did not take, so say so instead of looping.
 */
export function guardSession(base: typeof fetch, deps: Deps = live): typeof fetch {
  return async (input, init) => {
    const res = await base(input, init);
    if (!deps.web() || (res.status !== 401 && res.status !== 403)) return res;
    if (!(res.headers.get('content-type') ?? '').includes('text/html')) return res;
    const url = toUrl(input);
    if (!url || url.origin !== window.location.origin || !DOOR_PATH.test(url.pathname)) return res;
    let last = 0;
    try {
      last = Number(sessionStorage.getItem(STAMP)) || 0;
    } catch {
      // storage blocked: treated as no stamp, the redirect still happens
    }
    if (deps.now() - last < WINDOW_MS) throw new Error(ENDED[deps.lang()]);
    try {
      sessionStorage.setItem(STAMP, String(deps.now()));
    } catch {
      // see above
    }
    const here = window.location.pathname + window.location.search;
    deps.go(`/oauth2/start?rd=${encodeURIComponent(here)}`);
    return new Promise<Response>(() => {});
  };
}

export function installSessionGuard(): void {
  if (webBuild()) window.fetch = guardSession(window.fetch.bind(window));
}
