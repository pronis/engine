// The door a phone talks to. A build made for one owner has it compiled in (VITE_API_URL); the
// public build asks the person at first run and keeps the answer here. This is the single place
// the engine URL of a remote build is decided.
const KEY = 'pronis-door';

/** The address a friend's Pronis shows on its Sharing panel, as `https://host[:port]`; null if it is not one. */
export function normalizeDoor(raw: string): string | null {
  const text = raw.trim().replace(/\/+$/, '').replace(/\/(agent|v1)$/, '');
  try {
    const url = new URL(text);
    if (url.protocol !== 'https:' || !url.hostname || url.pathname !== '/') return null;
    return url.origin;
  } catch {
    return null;
  }
}

export function savedDoor(): string {
  try {
    return localStorage.getItem(KEY) ?? '';
  } catch {
    return '';
  }
}

export function saveDoor(door: string): void {
  try {
    localStorage.setItem(KEY, door);
  } catch {}
}

/** The remote engine's URL: the build's own, else `<saved door>/agent`, else '' (not chosen yet). */
export function engineUrl(): string {
  if (import.meta.env.VITE_API_URL) return import.meta.env.VITE_API_URL;
  const door = savedDoor();
  return door ? `${door}/agent` : '';
}

/** The words the desktop (door_model) and the phone share for a site that wants a sign-in; the Rust side says the same. */
export const SIGN_IN_NEEDED = 'Your friend’s Pronis has a website. Sign in there to connect this phone.';
export const SIGNED_OUT = 'Signed out of your friend’s Pronis: sign in again.';

/** A tailnet or local address: an IP in a private range, loopback, link-local or 100.64.0.0/10, `localhost`, an IPv6 literal or `*.ts.net`. */
function isTailnetHost(host: string): boolean {
  const name = host.toLowerCase();
  if (name.startsWith('[') || name === 'localhost' || name.endsWith('.localhost') || name === 'ts.net' || name.endsWith('.ts.net')) return true;
  const ip = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(name);
  if (!ip) return false;
  const [a, b] = [Number(ip[1]), Number(ip[2])];
  return a === 10 || a === 127 || (a === 100 && b >= 64 && b < 128) || (a === 172 && b >= 16 && b < 32) || (a === 192 && b === 168) || (a === 169 && b === 254) || a === 0;
}

/** A friend's website (sign in with Google in the browser) rather than a tailnet door: https, no explicit port, not a tailnet or local address. Mirrors `is_tailnet_door` in door_link.rs. */
export function isSiteDoor(door: string): boolean {
  try {
    const url = new URL(door);
    return url.protocol === 'https:' && !url.port && !isTailnetHost(url.hostname);
  } catch {
    return false;
  }
}

/** Whether a `door_model` error asks for a sign-in (no token yet, or a revoked one), in the two openings the Rust side writes. */
// The desktop's text comes from Rust with a straight apostrophe and its own device word: match the shared start.
export const needsSignIn = (message: string): boolean => {
  const plain = message.replace(/’/g, "'");
  return plain.startsWith("Your friend's Pronis has a website. Sign in there") || plain.startsWith('Signed out of your friend');
};

// The phone's device token. Plain localStorage like the existing API key (`openjarvis-settings`); the
// Android Keystore is a named later step. The desktop keeps its token in the OS keychain instead.
const TOKEN_KEY = 'pronis-door-token';

export function doorToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? '';
  } catch {
    return '';
  }
}

/** The saved door's token for a request to `url`, and '' for any other origin: the token goes only to the door it was issued for. */
export function doorTokenFor(url: string): string {
  const token = doorToken();
  const door = savedDoor();
  if (!token || !door) return '';
  try {
    const page = typeof window !== 'undefined' && window.location?.href ? window.location.href : 'http://localhost/';
    return new URL(url, page).origin === new URL(door).origin ? token : '';
  } catch {
    return '';
  }
}

export function saveDoorToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {}
}

export function clearDoorToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {}
}

/** Whether the phone can reach the door, in plain words when it cannot. A site that wants a sign-in answers with `SIGN_IN_NEEDED`. */
export async function checkDoor(door: string, get: typeof fetch = fetch): Promise<string | null> {
  const site = isSiteDoor(door);
  // The token belongs to the door it was issued for: another address never sees it.
  const token = site && door === savedDoor() ? doorToken() : '';
  try {
    const res = await get(`${door}/agent/health`, {
      cache: 'no-store',
      redirect: 'manual',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      signal: AbortSignal.timeout(8000),
    });
    if (site) {
      const html = (res.headers?.get?.('content-type') ?? '').includes('text/html');
      if (token && res.status === 401) return SIGNED_OUT;
      if (res.type === 'opaqueredirect' || res.status === 0 || [301, 302, 303, 307, 308, 401, 403].includes(res.status) || (res.ok && html)) {
        return SIGN_IN_NEEDED;
      }
    }
    if (res.status === 403) return 'This address is not sharing with you yet. Ask your friend to add you to their list.';
    if (res.status === 401) return 'Your phone is not signed in to Tailscale. Open the Tailscale app, sign in, then try again.';
    if (res.status === 404) return 'That address answers, but it is not a Pronis. Check it against the one on your friend’s Sharing panel.';
    return null;
  } catch {
    return site
      ? 'Could not reach that address. Check your connection and that you typed it exactly as your friend gave it.'
      : 'Could not reach that address. Check that Tailscale is on and that you typed it exactly as your friend’s Sharing panel shows it, or use your friend’s website address (no Tailscale needed).';
  }
}

/** The model a friend's Pronis offers, read by the desktop app itself: the door allows no cross-origin reads. */
export async function doorModel(
  door: string,
  invoke?: (cmd: string, args: Record<string, unknown>) => Promise<string>,
): Promise<string> {
  const call = invoke ?? (await import('@tauri-apps/api/core')).invoke;
  try {
    return await call('door_model', { door });
  } catch (e) {
    throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : 'Could not read your friend\'s Pronis.');
  }
}

// ---- Signing in through the friend's website (PKCE, RFC 7636) ----

const b64url = (bytes: Uint8Array): string => {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};

/** 32 random bytes as 43 base64url characters: a PKCE verifier, or the state. */
export const randomToken = (): string => b64url(crypto.getRandomValues(new Uint8Array(32)));

/** The S256 challenge of a verifier. */
export async function challengeFor(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return b64url(new Uint8Array(digest));
}

export const LINK_REDIRECT = 'pronis://link';
export const LINK_DEVICE = 'Pronis on Android';

/** The page the system browser opens on the friend's website. */
export function linkUrl(site: string, challenge: string, state: string, redirect = LINK_REDIRECT, device = LINK_DEVICE): string {
  const q = new URLSearchParams({ challenge, method: 'S256', redirect, state, device });
  return `${site}/app/link?${q.toString()}`;
}

const PENDING_KEY = 'pronis-link-pending';
/** A sign-in not finished in this long is dropped. */
const PENDING_MS = 10 * 60 * 1000;

type Pending = { site: string; verifier: string; state: string; at: number };

/** The sign-in waiting for its return, or null when none or too old (an old one is removed). */
function readPending(now = Date.now()): Pending | null {
  try {
    const raw = localStorage.getItem(PENDING_KEY);
    if (!raw) return null;
    const pending = JSON.parse(raw) as Pending;
    if (typeof pending.at === 'number' && now - pending.at < PENDING_MS && pending.verifier && pending.state && pending.site) return pending;
    localStorage.removeItem(PENDING_KEY);
  } catch {
    // unreadable: treated as none
  }
  return null;
}

/**
 * Starts a sign-in: keeps the verifier and state for the return, then opens the browser. They live in localStorage
 * (not sessionStorage) so a phone that kills the app while the person is in the browser still finishes on the way back.
 */
export async function beginLink(site: string, open: (url: string) => Promise<void>): Promise<void> {
  const verifier = randomToken();
  const state = randomToken();
  localStorage.setItem(PENDING_KEY, JSON.stringify({ site, verifier, state, at: Date.now() }));
  await open(linkUrl(site, await challengeFor(verifier), state));
}

/** What the browser brought back through `pronis://link`: a code, a refusal, or not ours. */
export function parseLinkReturn(raw: string): { code: string; state: string } | { denied: true; state: string } | null {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== 'pronis:' || url.hostname !== 'link') return null;
  const state = url.searchParams.get('state') ?? '';
  const code = url.searchParams.get('code');
  if (code) return { code, state };
  return url.searchParams.get('error') ? { denied: true, state } : null;
}

export const stopLink = (): void => {
  try {
    localStorage.removeItem(PENDING_KEY);
  } catch {}
};
export const linkPending = (): boolean => readPending() !== null;

/**
 * Finishes a sign-in from the deep link: checks the state, swaps the code for the device token and keeps it.
 * Returns the door's address, or null when the link is not for a sign-in this app started (a stale or forged return changes nothing).
 */
export async function finishLink(raw: string, post: typeof fetch = fetch): Promise<{ site: string; login: string } | null> {
  const back = parseLinkReturn(raw);
  const pending = readPending();
  if (!back || !pending) return null;
  const { site, verifier, state } = pending;
  if (back.state !== state) return null;
  stopLink();
  if ('denied' in back) throw new Error('Sign-in cancelled. Press Sign in with Google to try again.');
  const res = await post(`${site}/app/token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: back.code, verifier }),
    redirect: 'manual',
  });
  if (!res.ok) throw new Error('Your friend’s Pronis refused that sign-in. Press Sign in with Google to try again.');
  const body = await res.json();
  if (typeof body?.token !== 'string' || !body.token.startsWith('pdt_')) {
    throw new Error('Your friend’s Pronis answered with an unexpected key; it may be too old for this. Use Tailscale instead.');
  }
  saveDoorToken(body.token);
  saveDoor(site);
  return { site, login: typeof body.login === 'string' ? body.login : '' };
}

/** Leaving the door: the site forgets this device, then the token goes. A failed call never blocks leaving. */
export async function signOutDoor(door: string, send: typeof fetch = fetch): Promise<void> {
  const token = doorToken();
  clearDoorToken();
  if (!token || !isSiteDoor(door)) return;
  try {
    await send(`${door}/app/token`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(5000) });
  } catch {}
}

/** Leaves the saved door for good: the site forgets this device and the app asks for an address again. */
export async function leaveDoor(send: typeof fetch = fetch): Promise<void> {
  await signOutDoor(savedDoor(), send);
  try {
    localStorage.removeItem(KEY);
  } catch {}
}

/** The signed-out notice the door form shows after a revoked token cleared itself. */
export const SIGNED_OUT_EVENT = 'pronis-door-signed-out';

/** A 401 `signed_out` from the door (a request to `url`; another origin's 401 never clears it): the token is dead, so it goes and the app asks for a sign-in. Returns whether it was one. */
export async function handleSignedOut(res: Response, url: string): Promise<boolean> {
  if (res.status !== 401 || !doorTokenFor(url)) return false;
  try {
    const body = await res.clone().json();
    if (body?.error?.type !== 'signed_out') return false;
  } catch {
    return false;
  }
  clearDoorToken();
  window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
  return true;
}

// ---- The desktop's door token, for the webview's own calls to a friend's door ----

let desktopToken: { site: string; token: string } | null = null;

/** The desktop's token and the site it was made for (Rust holds both in the keychain); none when the source is not a door. Kept in memory only. */
export async function desktopDoorToken(invoke?: (cmd: string) => Promise<unknown>): Promise<{ site: string; token: string }> {
  if (desktopToken !== null) return desktopToken;
  let found: { site: string; token: string } = { site: '', token: '' };
  try {
    const call = invoke ?? (await import('@tauri-apps/api/core')).invoke;
    const pair = (await call('door_token')) as [string, string] | null;
    if (pair) found = { site: pair[0], token: pair[1] };
  } catch {
    return { site: '', token: '' };
  }
  desktopToken = found;
  return desktopToken;
}

export const forgetDesktopDoorToken = (): void => { desktopToken = null; };

const sameOrigin = (a: string, b: string): boolean => {
  try {
    return new URL(a).origin === new URL(b).origin;
  } catch {
    return false;
  }
};

/** The Authorization header for a call to `url`: the phone's or the desktop's token only when `url` is the door that token was made for, else none. */
export async function doorAuth(url: string): Promise<Record<string, string>> {
  const phone = doorTokenFor(url);
  if (phone) return { Authorization: `Bearer ${phone}` };
  const { site, token } = await desktopDoorToken();
  return token && sameOrigin(url, site) ? { Authorization: `Bearer ${token}` } : {};
}
