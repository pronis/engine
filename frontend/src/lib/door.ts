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

/** Whether the phone can reach the door, in plain words when it cannot. */
export async function checkDoor(door: string, get: typeof fetch = fetch): Promise<string | null> {
  try {
    const res = await get(`${door}/agent/health`, { cache: 'no-store', signal: AbortSignal.timeout(8000) });
    if (res.status === 403) return 'This address is not sharing with you yet. Ask your friend to add you to their list.';
    if (res.status === 401) return 'Your phone is not signed in to Tailscale. Open the Tailscale app, sign in, then try again.';
    if (res.status === 404) return 'That address answers, but it is not a Pronis. Check it against the one on your friend’s Sharing panel.';
    return null;
  } catch {
    return 'Could not reach that address. Check that Tailscale is on and that you typed it exactly as your friend’s Sharing panel shows it.';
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
