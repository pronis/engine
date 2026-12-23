import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { askWebNotifyPermission, notifyWhenAway } from './answer-notify';

const made: Array<{ title: string; opts: unknown }> = [];
const requestPermission = vi.fn(async () => 'granted');
let visibility: 'visible' | 'hidden';
let listeners: Record<string, () => void>;
let doc: { title: string; visibilityState: string; hasFocus: () => boolean; addEventListener: (e: string, f: () => void) => void; removeEventListener: (e: string, f: () => void) => void };

function setup(permission: NotificationPermission | null, tauri = false) {
  class FakeNotification {
    static permission = permission;
    static requestPermission = requestPermission;
    constructor(title: string, opts?: unknown) {
      made.push({ title, opts });
    }
  }
  const win: Record<string, unknown> = tauri ? { __TAURI_INTERNALS__: {} } : {};
  if (permission !== null) win.Notification = FakeNotification;
  vi.stubGlobal('window', win);
  if (permission !== null) vi.stubGlobal('Notification', FakeNotification);
  doc = {
    title: 'Chat',
    get visibilityState() {
      return visibility;
    },
    hasFocus: () => true,
    addEventListener: (e, f) => {
      listeners[e] = f;
    },
    removeEventListener: (e) => {
      delete listeners[e];
    },
  } as typeof doc;
  vi.stubGlobal('document', doc);
}

describe('web notifications', () => {
  beforeEach(() => {
    made.length = 0;
    requestPermission.mockClear();
    visibility = 'hidden';
    listeners = {};
  });
  afterEach(() => vi.unstubAllGlobals());

  it('hidden + granted builds a Notification and flags the tab title', async () => {
    setup('granted');
    await notifyWhenAway('Answer ready', 'hi');
    expect(made).toEqual([{ title: 'Answer ready', opts: { body: 'hi' } }]);
    expect(doc.title).toBe('(1) Chat');
    visibility = 'visible';
    listeners.visibilitychange();
    expect(doc.title).toBe('Chat');
  });

  it('does not stack the title prefix', async () => {
    setup('granted');
    await notifyWhenAway('a', 'x');
    await notifyWhenAway('b', 'y');
    expect(doc.title).toBe('(1) Chat');
  });

  it('visible page: nothing', async () => {
    setup('granted');
    visibility = 'visible';
    await notifyWhenAway('a', 'x');
    expect(made).toEqual([]);
    expect(doc.title).toBe('Chat');
  });

  it.each(['default', 'denied'] as const)('permission %s: no notification, no request', async (p) => {
    setup(p);
    await notifyWhenAway('a', 'x');
    expect(made).toEqual([]);
    expect(requestPermission).not.toHaveBeenCalled();
  });

  it('no Notification API: silent', async () => {
    setup(null);
    await expect(notifyWhenAway('a', 'x')).resolves.toBeUndefined();
  });

  it('askWebNotifyPermission asks only on default, only outside the shell', () => {
    setup('default');
    askWebNotifyPermission();
    expect(requestPermission).toHaveBeenCalledTimes(1);
    setup('denied');
    askWebNotifyPermission();
    setup('default', true);
    askWebNotifyPermission();
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });
});
