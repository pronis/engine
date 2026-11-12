import { renderToStaticMarkup } from 'react-dom/server';
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { UpdateBanner } from '../components/Desktop/UpdateChecker';
import { checkAndroidUpdate, doorOf, isAndroidApp, isNewerVersion } from './androidUpdate';

const DOOR = 'https://hai.example.ts.net:18710';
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
  const apk = `${DOOR}/updates/HAI-OS_1.0.9.apk`;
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
    expect(get).toHaveBeenCalledWith(`${DOOR}/updates/android.json?current=1.0.8`);
  });
  it('reads android-owner.json in the owner build, so a friend release cannot replace it', async () => {
    vi.stubEnv('VITE_OWNER_TALK', '1');
    const get = vi.fn(answer({ version: '1.0.9', url: apk }));
    await checkAndroidUpdate(DOOR, '1.0.8', get);
    expect(get).toHaveBeenCalledWith(`${DOOR}/updates/android-owner.json?current=1.0.8`);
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
