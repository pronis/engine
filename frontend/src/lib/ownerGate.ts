// Whether the person at this app is the owner of the box it is connected to. The door decides
// (GET /owner answers for the caller's Tailscale login); the app only decides what to show:
// Talk, the Talk sidebar entry and owner approvals. Anything but a clear yes is "not owner", and
// a guest is told nothing. A build made with VITE_OWNER_TALK=1 (the owner's own APK) is owner
// without asking, as it always was.
import { useSyncExternalStore } from 'react';
import { doorOf } from './androidUpdate';
import { isTauri } from './api';
import { engineUrl } from './door';

const ASK_TIMEOUT_MS = 8000;

let confirmed = false;
// The `<door>/agent` address the yes came from: the Talk socket opens on it.
let confirmedBase: string | undefined;
// Each question gets a number, so a slow answer never overrides a newer one.
let asks = 0;
const listeners = new Set<() => void>();

const forced = (): boolean => import.meta.env.VITE_OWNER_TALK === '1';

/** Owner features are shown: the build says so, or the door said so. */
export const isOwner = (): boolean => forced() || confirmed;

/** The door's address the Talk socket opens on, when the door (not the build) made this app an owner's. */
export const ownerBase = (): string | undefined => (forced() ? undefined : confirmedBase);

function setOwner(next: boolean, base?: string): void {
  const changed = confirmed !== next || confirmedBase !== base;
  confirmed = next;
  confirmedBase = next ? base : undefined;
  if (changed) listeners.forEach((l) => l());
}

export function useOwner(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    isOwner,
    isOwner,
  );
}

/** The door this app is connected to, or null when it has none: the web build, and the desktop app on a model on this computer or an own key. */
export async function ownerDoor(): Promise<string | null> {
  if (import.meta.env.VITE_REMOTE_AGENT) {
    const url = engineUrl();
    return url ? doorOf(url) : null;
  }
  if (!isTauri()) return null;
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    return (await invoke<string | null>('guest_door')) || null;
  } catch {
    return null;
  }
}

/** True only when the door answers 200 with `{"owner": true}`; any other answer (an older door's 404, a refusal, a guest) is false. Null when the door gave no answer: a timeout, the network, a 5xx from a door that is starting. */
export async function askDoor(door: string, get: typeof fetch = fetch): Promise<boolean | null> {
  let res: Response;
  try {
    res = await get(`${door}/owner`, { cache: 'no-store', signal: AbortSignal.timeout(ASK_TIMEOUT_MS) });
  } catch {
    return null;
  }
  if (res.status >= 500) return null;
  if (!res.ok) return false;
  try {
    return (await res.json())?.owner === true;
  } catch {
    return false;
  }
}

/** Ask the door now; call it after connecting and again when the app comes back or the network does. */
export async function refreshOwner(get: typeof fetch = fetch): Promise<boolean> {
  if (forced()) return true;
  const mine = ++asks;
  const door = await ownerDoor();
  const base = door ? `${door}/agent` : undefined;
  const answer = door ? await askDoor(door, get) : false;
  // No answer (a phone resuming before its network is back) keeps what the same door last said;
  // the door still checks the login on every owner route.
  const yes = answer ?? (confirmed && confirmedBase === base);
  if (mine === asks) setOwner(yes, base);
  return mine === asks ? yes : isOwner();
}

let talkOpened = false;

/** Start the Talk socket for an owner and close it for anyone else. Talk is imported only for an owner, or to close what an owner had open. */
export async function followOwner(owner: boolean): Promise<void> {
  if (owner) {
    talkOpened = true;
    (await import('./talkLive')).startTalk(ownerBase());
  } else if (talkOpened) {
    talkOpened = false;
    (await import('./talkLive')).stopTalk();
  }
}
