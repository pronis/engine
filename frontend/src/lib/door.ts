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
export const SIGN_IN_NEEDED = 'Your friend’s Pronis has a website. Sign in there to connect this computer.';
export const SIGNED_OUT = 'Signed out of your friend’s Pronis: sign in again.';

/** A friend's website (sign in with Google in the browser) rather than a tailnet door: https, not `*.ts.net`, and no explicit port. Mirrors `is_tailnet_door` in door_link.rs. */
export function isSiteDoor(door: string): boolean {
  try {
    const url = new URL(door);
    return url.protocol === 'https:' && !url.port && url.hostname !== 'ts.net' && !url.hostname.endsWith('.ts.net');
  } catch {
    return false;
  }
}

/** Whether a `door_model` error asks for a sign-in (no token yet, or a revoked one), in the two openings the Rust side writes. */
export const needsSignIn = (message: string): boolean => message === SIGN_IN_NEEDED || message.startsWith('Signed out of your friend');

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

/** Starts a sign-in: keeps the verifier and state for the return (sessionStorage outlives the app going to the background), opens the browser. */
export async function beginLink(site: string, open: (url: string) => Promise<void>): Promise<void> {
  const verifier = randomToken();
  const state = randomToken();
  sessionStorage.setItem(PENDING_KEY, JSON.stringify({ site, verifier, state }));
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

export const stopLink = (): void => sessionStorage.removeItem(PENDING_KEY);
export const linkPending = (): boolean => !!sessionStorage.getItem(PENDING_KEY);

/**
 * Finishes a sign-in from the deep link: checks the state, swaps the code for the device token and keeps it.
 * Returns the door's address, or null when the link is not for a sign-in this app started (a stale or forged return changes nothing).
 */
export async function finishLink(raw: string, post: typeof fetch = fetch): Promise<{ site: string; login: string } | null> {
  const back = parseLinkReturn(raw);
  const pending = sessionStorage.getItem(PENDING_KEY);
  if (!back || !pending) return null;
  const { site, verifier, state } = JSON.parse(pending) as { site: string; verifier: string; state: string };
  if (back.state !== state) return null;
  stopLink();
  if ('denied' in back) throw new Error('Sign-in cancelled. Press Sign in to try again.');
  const res = await post(`${site}/app/token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: back.code, verifier }),
    redirect: 'manual',
  });
  if (!res.ok) throw new Error('Your friend’s Pronis refused that sign-in. Press Sign in to try again.');
  const body = await res.json();
  if (typeof body?.token !== 'string' || !body.token) throw new Error('Your friend’s Pronis answered something this app does not know.');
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

/** A 401 `signed_out` from the door: the token is dead, so it goes and the app asks for a sign-in. Returns whether it was one. */
export async function handleSignedOut(res: Response): Promise<boolean> {
  if (res.status !== 401 || !doorToken()) return false;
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

let desktopToken: string | null = null;

/** The desktop's token for the saved door (Rust holds it in the keychain); '' when the source is not a door. Kept in memory only. */
export async function desktopDoorToken(invoke?: (cmd: string) => Promise<string | null>): Promise<string> {
  if (desktopToken !== null) return desktopToken;
  try {
    const call = invoke ?? (await import('@tauri-apps/api/core')).invoke;
    desktopToken = (await call('door_token')) || '';
  } catch {
    return '';
  }
  return desktopToken;
}

export const forgetDesktopDoorToken = (): void => { desktopToken = null; };

/** The Authorization header for a call to the friend's door: the phone's token, else the desktop's, else none. */
export async function doorAuth(): Promise<Record<string, string>> {
  const token = doorToken() || (await desktopDoorToken());
  return token ? { Authorization: `Bearer ${token}` } : {};
}
