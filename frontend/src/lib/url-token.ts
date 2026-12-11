/**
 * A browser cannot be launched with a header, so HAI OS opens the engine's page as
 * `/?token=<secret>` once, with `&model=<id>` for the model its cockpit has picked. Imported first in main.tsx: the store reads the saved
 * settings at import, and must see the key or its next save would erase it.
 */
const SETTINGS_KEY = 'openjarvis-settings';

type Store = Pick<Storage, 'getItem' | 'setItem'>;

export function adoptUrlToken(href: string, storage: Store, replace: (url: string) => void): void {
  const url = new URL(href);
  const token = url.searchParams.get('token');
  const model = url.searchParams.get('model');
  if (!token && !model) return;
  let saved: Record<string, unknown> = {};
  try {
    const parsed = JSON.parse(storage.getItem(SETTINGS_KEY) || '{}');
    if (parsed && typeof parsed === 'object') saved = parsed;
  } catch {
    // unreadable settings are the store's defaults anyway; the key is what this call owes
  }
  const handed = model ? { defaultModel: model, handedModel: model } : {};
  storage.setItem(SETTINGS_KEY, JSON.stringify({ ...saved, ...(token ? { apiKey: token } : {}), ...handed }));
  url.searchParams.delete('token');
  url.searchParams.delete('model');
  // out of the address bar and history, so a shared screenshot or link never carries it
  replace(url.pathname + url.search + url.hash);
}

if (typeof window !== 'undefined' && typeof localStorage !== 'undefined') {
  try {
    adoptUrlToken(window.location.href, localStorage, (u) => window.history.replaceState(null, '', u));
  } catch {
    // storage blocked: the page still runs, it only stays unauthenticated
  }
}
