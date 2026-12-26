/** Where the app goes when it starts on `/`: the owner build opens on Talk, which shows the live
 * talk (the last one), the rest of the app a tap away; every other build stays on its chat.
 * Read once at start, so the sidebar's Chat still reaches `/`. */
export function startPath(ownerTalk: boolean, path: string): string | null {
  return ownerTalk && path === '/' ? '/talk' : null;
}

/** The pages mounted only for the box's owner (App.tsx). */
export const OWNER_PATHS = ['/talk', '/events'];

/** Talk and Events and news are part of the owner view: when that view turns off while one is on screen, the app leaves it. */
export function leavesTalk(wasOwner: boolean, owner: boolean, path: string): boolean {
  return wasOwner && !owner && OWNER_PATHS.includes(path);
}
