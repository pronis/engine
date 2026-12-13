import { renderToStaticMarkup } from 'react-dom/server';
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { UpdateBanner } from '../components/Desktop/UpdateChecker';
import { checkAndroidUpdate, doorOf, installAndroidUpdate, isAndroidApp, isNewerVersion } from './androidUpdate';

const openUrl = vi.fn(async () => {});
vi.mock('@tauri-apps/plugin-opener', () => ({ openUrl }));

const DOOR = 'https://pronis.example.ts.net:18710';
const answer = (body: unknown, ok = true) => (async () => ({ ok, json: async () => body })) as unknown as typeof fetch;

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('isNewerVersion', () => {
  it('compares each part as a number, not as text', () => {
    expect(isNewerVersion('1.0.10', '1.0.9')).toBe(true);
    expect(isNewerVersion('1.1.0', '1.0.9')).toBe(true);
    expect(isNewerVersion('1.0.9', '1.0.9')).toBe(false);
    expect(isNewerVersion('1.0.8', '1.0.9')).toBe(false);
    expect(isNewerVersion('1.0.1', '1.0')).toBe(true);
  });
  it('is never newer when either side is not a version (a build with no stamp)', () => {
    expect(isNewerVersion('1.0.9', '')).toBe(false);
    expect(isNewerVersion('beta', '1.0.0')).toBe(false);
  });
});

describe('doorOf', () => {
  it('strips the /agent suffix and trailing slashes', () => {
    expect(doorOf(`${DOOR}/agent`)).toBe(DOOR);
    expect(doorOf(`${DOOR}/agent/`)).toBe(DOOR);
  });
});

describe('isAndroidApp', () => {
  it('needs the remote-agent build inside a Tauri webview', () => {
    expect(isAndroidApp()).toBe(false);
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    expect(isAndroidApp()).toBe(false);
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    expect(isAndroidApp()).toBe(true);
  });
});

describe('checkAndroidUpdate', () => {
  const apk = `${DOOR}/updates/Pronis_1.0.9.apk`;
  it('offers a newer APK, and the banner names it', () => {
    return checkAndroidUpdate(DOOR, '1.0.8', answer({ version: '1.0.9', url: apk })).then((found) => {
      expect(found).toEqual({ version: '1.0.9', url: apk });
      const html = renderToStaticMarkup(createElement(UpdateBanner, {
        state: 'available', version: found!.version, progress: 0, errorMsg: '', showDisable: false,
        onDownload() {}, onRelaunch() {}, onLater() {}, onDisable() {},
      }));
      expect(html).toContain('New update 1.0.9 available');
    });
  });
  it('asks the door for android.json with the running version', async () => {
    const get = vi.fn(answer({ version: '1.0.9', url: apk }));
    await checkAndroidUpdate(DOOR, '1.0.8', get);
    // Never from the WebView's cache: the URL is the same on every check and a cached manifest hides a release.
    expect(get).toHaveBeenCalledWith(`${DOOR}/updates/android.json?current=1.0.8`, { cache: 'no-store' });
  });
  it('reads android-owner.json in the owner build, so a friend release cannot replace it', async () => {
    vi.stubEnv('VITE_OWNER_TALK', '1');
    const get = vi.fn(answer({ version: '1.0.9', url: apk }));
    await checkAndroidUpdate(DOOR, '1.0.8', get);
    // Never from the WebView's cache: the URL is the same on every check and a cached manifest hides a release.
    expect(get).toHaveBeenCalledWith(`${DOOR}/updates/android-owner.json?current=1.0.8`, { cache: 'no-store' });
  });
  it('offers nothing for the same version, an older one, a refusal or a network error', async () => {
    expect(await checkAndroidUpdate(DOOR, '1.0.9', answer({ version: '1.0.9', url: apk }))).toBeNull();
    expect(await checkAndroidUpdate(DOOR, '1.0.9', answer({ version: '1.0.8', url: apk }))).toBeNull();
    expect(await checkAndroidUpdate(DOOR, '1.0.8', answer({}, false))).toBeNull();
    expect(await checkAndroidUpdate(DOOR, '1.0.8', (async () => { throw new Error('offline'); }) as typeof fetch)).toBeNull();
  });
  it('refuses an APK that is not on the door', async () => {
    expect(await checkAndroidUpdate(DOOR, '1.0.8', answer({ version: '1.0.9', url: 'https://evil.example/a.apk' }))).toBeNull();
    expect(await checkAndroidUpdate(DOOR, '1.0.8', answer({ version: '1.0.9' }))).toBeNull();
  });
});

// The manifest's size and SHA-256 (guest-updates.py android) are what the shell checks the
// download against before Android's installer sees it (UpdateInstaller.kt, ApkTest.kt).
describe('one-tap Android update', () => {
  const apk = `${DOOR}/updates/Pronis_1.0.9.apk`;
  const sha256 = 'ab'.repeat(32);

  it('keeps the size and checksum of a manifest that has them, and drops malformed ones', async () => {
    expect(await checkAndroidUpdate(DOOR, '1.0.8', answer({ version: '1.0.9', url: apk, size: 1234, sha256 })))
      .toEqual({ version: '1.0.9', url: apk, size: 1234, sha256 });
    for (const bad of [{ size: 1234 }, { size: -1, sha256 }, { size: 1.5, sha256 }, { size: 1234, sha256: 'AB'.repeat(32) }, { size: 1234, sha256: 'abc' }]) {
      expect(await checkAndroidUpdate(DOOR, '1.0.8', answer({ version: '1.0.9', url: apk, ...bad }))).toEqual({ version: '1.0.9', url: apk });
    }
  });

  it('hands a checked update to the shell and passes its progress on', async () => {
    const listeners: ((e: Event) => void)[] = [];
    const install = vi.fn();
    vi.stubGlobal('window', {
      HaiUpdate: { install },
      addEventListener: (_: string, f: (e: Event) => void) => listeners.push(f),
      removeEventListener: () => {},
    });
    const heard: string[] = [];
    await installAndroidUpdate({ version: '1.0.9', url: apk, size: 1234, sha256 }, (p) => heard.push(p.state));
    expect(install).toHaveBeenCalledWith(apk, sha256, 1234);
    listeners[0]({ detail: { state: 'downloading', detail: '' } } as unknown as Event);
    listeners[0]({ detail: { state: 'failed', detail: 'mismatch' } } as unknown as Event);
    expect(heard).toEqual(['downloading', 'failed']);
    expect(openUrl).not.toHaveBeenCalled();
  });

  it('opens the browser for an update without a checksum, or in an app without the shell bridge', async () => {
    vi.stubGlobal('window', { HaiUpdate: { install: vi.fn() } });
    await installAndroidUpdate({ version: '1.0.9', url: apk });
    vi.stubGlobal('window', {});
    await installAndroidUpdate({ version: '1.0.9', url: apk, size: 1234, sha256 });
    expect(openUrl).toHaveBeenCalledTimes(2);
  });
});
