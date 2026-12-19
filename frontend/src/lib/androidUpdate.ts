// The phone app cannot use Tauri's updater plugin (desktop only). The door serves an
// `android.json` beside `latest.json` ({version, url, size, sha256}); the app compares, then
// installs the APK itself (HaiUpdate, UpdateInstaller.kt) or, from a manifest without the checksum
// or an app without the bridge, opens it in the browser as before.
export interface AndroidUpdate {
  version: string;
  url: string;
  /** bytes and SHA-256 of the APK, which the app checks before installing it */
  size?: number;
  sha256?: string;
}

/** How a one-tap install goes, from the shell's `pronis-update` events. */
export interface UpdateProgress {
  state: 'permission' | 'downloading' | 'installing' | 'failed';
  detail: string;
}

type Bridge = { install(url: string, sha256: string, size: number): void; manifest?(): string };
const bridge = (): Bridge | undefined =>
  typeof window === 'undefined' ? undefined : (window as unknown as { HaiUpdate?: Bridge }).HaiUpdate;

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

const RELEASES = 'https://github.com/pronis/engine/releases';

/** A public build (VITE_UPDATES=github) updates from the project's releases, never from a door, so an app that later connects to a friend's door still takes only what the project published. The owner's build is unchanged. */
export const updatesFromGithub = (): boolean => import.meta.env.VITE_UPDATES === 'github' && import.meta.env.VITE_OWNER_TALK !== '1';

/** Where the manifest is, and the only place its APK may be. */
export function updateSource(door: string): { manifest: (current: string) => string; apkPrefix: string } {
  if (updatesFromGithub()) {
    return { manifest: () => `${RELEASES}/latest/download/android.json`, apkPrefix: `${RELEASES}/download/` };
  }
  return {
    manifest: (current) => `${door}/updates/${updateManifest()}?current=${encodeURIComponent(current)}`,
    apkPrefix: `${door}/updates/`,
  };
}

/** The newer APK from the update source, or null when it is not newer, absent or unreachable. */
export async function checkAndroidUpdate(
  door: string,
  current: string,
  get: typeof fetch = fetch,
): Promise<AndroidUpdate | null> {
  try {
    // no-store: the URL is the same on every check, and the door's manifest has no Cache-Control,
    // so the WebView's heuristic cache kept showing an old release for days.
    const source = updateSource(door);
    // GitHub serves release files without CORS headers, so a public build reads the manifest through the shell.
    const shell = updatesFromGithub() ? bridge() : undefined;
    let m;
    if (shell?.manifest) {
      const text = shell.manifest();
      if (!text) return null;
      m = JSON.parse(text);
    } else {
      const res = await get(source.manifest(current), { cache: 'no-store' });
      if (!res.ok) return null;
      m = await res.json();
    }
    if (typeof m?.version !== 'string' || typeof m?.url !== 'string') return null;
    // The APK is only ever fetched from the update source itself, whatever the manifest says.
    if (!m.url.startsWith(source.apkPrefix)) return null;
    if (!isNewerVersion(m.version, current)) return null;
    const checked = Number.isSafeInteger(m.size) && m.size > 0 && typeof m.sha256 === 'string' && /^[0-9a-f]{64}$/.test(m.sha256);
    return { version: m.version, url: m.url, ...(checked ? { size: m.size, sha256: m.sha256 } : {}) };
  } catch {
    return null;
  }
}

/**
 * One tap: the shell downloads, checks and installs the APK, and `onProgress` hears how it goes.
 * Without the checksum or the bridge (an older app or manifest) the browser downloads it instead.
 */
export async function installAndroidUpdate(update: AndroidUpdate, onProgress: (p: UpdateProgress) => void = () => {}): Promise<void> {
  const shell = bridge();
  if (shell && update.sha256 && update.size) {
    const hear = (e: Event) => {
      const p = (e as CustomEvent<UpdateProgress>).detail;
      onProgress(p);
      if (p.state === 'failed' || p.state === 'permission') window.removeEventListener('pronis-update', hear);
    };
    window.addEventListener('pronis-update', hear);
    shell.install(update.url, update.sha256, update.size);
    return;
  }
  const { openUrl } = await import('@tauri-apps/plugin-opener');
  await openUrl(update.url);
}
