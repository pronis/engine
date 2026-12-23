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
