// The phone's way back from the browser sign-in: Android hands `pronis://link?code=...&state=...` to the
// running app (or starts it with it), and the deep-link plugin tells the page.
import { finishLink } from './door';

/**
 * Listens for the sign-in's return while `onDone` or `onError` is wanted. A link that is not ours (no sign-in
 * waiting, another state) is ignored by `finishLink`. Returns the stop function.
 */
export async function watchLinkReturn(
  onDone: (door: string) => void,
  onError: (message: string) => void,
): Promise<() => void> {
  const { getCurrent, onOpenUrl } = await import('@tauri-apps/plugin-deep-link');
  const handle = async (urls: string[] | null) => {
    for (const url of urls ?? []) {
      try {
        const done = await finishLink(url);
        if (done) onDone(done.site);
      } catch (e) {
        onError(e instanceof Error ? e.message : String(e));
      }
    }
  };
  void getCurrent().then(handle).catch(() => {});
  return onOpenUrl((urls) => void handle(urls));
}

/** Opens the friend's sign-in page in the system browser. */
export async function openInBrowser(url: string): Promise<void> {
  const { openUrl } = await import('@tauri-apps/plugin-opener');
  await openUrl(url);
}

/**
 * The app was started by the return link (the phone killed it while the person was in the browser): finishes that
 * sign-in from the launch URL. `site` on success, `error` when the site refused, null when the launch was not a return.
 */
export async function resumeLinkFromLaunch(
  current: () => Promise<string[] | null> = async () => (await import('@tauri-apps/plugin-deep-link')).getCurrent(),
): Promise<{ site: string } | { error: string } | null> {
  let urls: string[] | null = null;
  try {
    urls = await current();
  } catch {
    return null;
  }
  for (const url of urls ?? []) {
    try {
      const done = await finishLink(url);
      if (done) return { site: done.site };
    } catch (e) {
      return { error: e instanceof Error ? e.message : String(e) };
    }
  }
  return null;
}
