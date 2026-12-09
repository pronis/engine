/** Where the app goes when it starts on `/`: the owner build opens on Talk, which shows the live
 * talk (the last one), the rest of the app a tap away; every other build stays on its chat.
 * Read once at start, so the sidebar's Chat still reaches `/`. */
export function startPath(ownerTalk: boolean, path: string): string | null {
  return ownerTalk && path === '/' ? '/talk' : null;
}
