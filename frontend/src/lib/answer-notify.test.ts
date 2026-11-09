import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const send = vi.fn();
vi.mock('@tauri-apps/plugin-notification', () => ({
  isPermissionGranted: vi.fn(async () => true),
  requestPermission: vi.fn(async () => 'granted'),
  sendNotification: (...a: unknown[]) => send(...a),
}));

import { notifyAnswerReady, previewText } from './answer-notify';

const setTauri = (on: boolean) => vi.stubGlobal('window', on ? { __TAURI_INTERNALS__: {} } : {});
const setFocus = (v: boolean) => vi.stubGlobal('document', { hasFocus: () => v });

describe('notifyAnswerReady', () => {
  beforeEach(() => send.mockClear());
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

  it('stays silent while focused', async () => {
    setTauri(true);
    setFocus(true);
    await notifyAnswerReady('hello');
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
