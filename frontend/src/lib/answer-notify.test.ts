import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const send = vi.fn();
const granted = vi.fn(async () => true);
const ask = vi.fn(async () => 'granted');
vi.mock('@tauri-apps/plugin-notification', () => ({
  isPermissionGranted: () => granted(),
  requestPermission: () => ask(),
  sendNotification: (...a: unknown[]) => send(...a),
}));

import { notifyAnswerReady, notifyWhenAway, previewText } from './answer-notify';

const setTauri = (on: boolean) => vi.stubGlobal('window', on ? { __TAURI_INTERNALS__: {} } : {});
const setFocus = (v: boolean, visibility: 'visible' | 'hidden' = 'visible') =>
  vi.stubGlobal('document', { hasFocus: () => v, visibilityState: visibility });

describe('notifyAnswerReady', () => {
  beforeEach(() => {
    send.mockClear();
    ask.mockClear();
    granted.mockClear();
    granted.mockImplementation(async () => true);
    ask.mockImplementation(async () => 'granted');
  });
  afterEach(() => vi.unstubAllGlobals());

  it('notifies once with a truncated plain body when unfocused', async () => {
    setTauri(true);
    setFocus(false);
    await notifyAnswerReady(`# Title\n\n**bold** [link](http://x) ${'word '.repeat(60)}`);
    expect(send).toHaveBeenCalledTimes(1);
    const { title, body } = send.mock.calls[0][0];
    expect(title).toBe('Answer ready');
    expect(body.startsWith('Title bold link word')).toBe(true);
    expect(body.length).toBe(101);
    expect(body.endsWith('…')).toBe(true);
  });

  it('on the desktop shell sends title and body only: its plugin reads icon as a freedesktop name', async () => {
    setTauri(true);
    setFocus(false, 'hidden');
    await notifyWhenAway('Approval waiting', 'bash · coder');
    expect(send).toHaveBeenCalledWith({ title: 'Approval waiting', body: 'bash · coder' });
  });

  it('on the Android app names the status-bar glyph and accent', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', 'https://door');
    setTauri(true);
    setFocus(false, 'hidden');
    await notifyWhenAway('Approval waiting', 'bash · coder');
    expect(send).toHaveBeenCalledWith({
      title: 'Approval waiting',
      body: 'bash · coder',
      icon: 'ic_stat_pronis',
      iconColor: '#00E5CC',
      largeIcon: 'ic_face_large',
    });
    vi.unstubAllEnvs();
  });

  it('stays silent while focused', async () => {
    setTauri(true);
    setFocus(true);
    await notifyAnswerReady('hello');
    expect(send).not.toHaveBeenCalled();
  });

  it('notifies when the page is hidden, even if focus is reported', async () => {
    setTauri(true);
    setFocus(true, 'hidden');
    await notifyAnswerReady('hello');
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('on the Android build (remote agent) a visible page stays silent despite no focus, a hidden one notifies', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', 'https://door');
    setTauri(true);
    setFocus(false, 'visible');
    await notifyAnswerReady('hello');
    expect(send).not.toHaveBeenCalled();
    setFocus(false, 'hidden');
    await notifyAnswerReady('hello');
    expect(send).toHaveBeenCalledTimes(1);
    vi.unstubAllEnvs();
  });

  it('asks for permission once when it is not granted, then sends', async () => {
    setTauri(true);
    setFocus(false, 'hidden');
    granted.mockImplementation(async () => false);
    await notifyAnswerReady('hello');
    expect(ask).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('sends nothing when the permission is denied', async () => {
    setTauri(true);
    setFocus(false, 'hidden');
    granted.mockImplementation(async () => false);
    ask.mockImplementation(async () => 'denied');
    await notifyAnswerReady('hello');
    expect(send).not.toHaveBeenCalled();
  });

  it('does not throw when the plugin rejects', async () => {
    setTauri(true);
    setFocus(false, 'hidden');
    granted.mockImplementation(async () => {
      throw new Error('plugin missing');
    });
    await expect(notifyAnswerReady('hello')).resolves.toBeUndefined();
    expect(send).not.toHaveBeenCalled();
  });

  it('is a no-op outside Tauri', async () => {
    setTauri(false);
    setFocus(false);
    await expect(notifyAnswerReady('hello')).resolves.toBeUndefined();
    expect(send).not.toHaveBeenCalled();
  });

  it('strips think blocks and code fences', () => {
    expect(previewText('<think>x</think>Hi\n```js\ncode\n```\nthere')).toBe('Hi there');
  });
});
