// The phone app cannot use Tauri's updater plugin (desktop only). The door serves an
// `android.json` beside `latest.json` ({version, url}); the app compares and opens the APK.
export interface AndroidUpdate {
  version: string;
  url: string;
}

/** The phone app: a Tauri webview built with a remote engine (VITE_REMOTE_AGENT). */
export function isAndroidApp(): boolean {
  return !!import.meta.env.VITE_REMOTE_AGENT && typeof window !== 'undefined'
    && !!(window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
}

/** True when `candidate` is a higher dotted version than `current` (missing parts are 0). */
export function isNewerVersion(candidate: string, current: string): boolean {
  const parts = (v: string) => v.split('.').map((p) => parseInt(p, 10));
  const a = parts(candidate);
  const b = parts(current);
  if (a.some(Number.isNaN) || b.some(Number.isNaN)) return false;
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d > 0;
  }
  return false;
}

/** The door is the engine URL without its `/agent` suffix (the build's VITE_API_URL). */
export function doorOf(apiUrl: string): string {
  return apiUrl.replace(/\/+$/, '').replace(/\/agent$/, '');
}

/** The owner's build (Talk) follows its own manifest, so a friend's release never replaces it. */
export const updateManifest = (): string => (import.meta.env.VITE_OWNER_TALK === '1' ? 'android-owner.json' : 'android.json');

/** The door's newer APK, or null when it is not newer, absent or unreachable. */
export async function checkAndroidUpdate(
  door: string,
  current: string,
  get: typeof fetch = fetch,
): Promise<AndroidUpdate | null> {
  try {
    const res = await get(`${door}/updates/${updateManifest()}?current=${encodeURIComponent(current)}`);
    if (!res.ok) return null;
    const m = await res.json();
    if (typeof m?.version !== 'string' || typeof m?.url !== 'string') return null;
    // The APK is only ever fetched from the door itself, whatever the manifest says.
    if (!m.url.startsWith(`${door}/updates/`)) return null;
    return isNewerVersion(m.version, current) ? { version: m.version, url: m.url } : null;
  } catch {
    return null;
  }
}
