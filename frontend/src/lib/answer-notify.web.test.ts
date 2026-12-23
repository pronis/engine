import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { askWebNotifyPermission, notifyWhenAway } from './answer-notify';
import { notifyApprovalWaiting, onFreshApprovals } from '../components/Dock/ApprovalsTab';

const overTalk = vi.hoisted(() => {
  // importing the dock pulls in modules that read localStorage at load
  const mem = new Map<string, string>();
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (k: string) => mem.get(k) ?? null,
    setItem: (k: string, v: string) => void mem.set(k, v),
    removeItem: (k: string) => void mem.delete(k),
  };
  return { on: false };
});
vi.mock('./ownerGate', async (orig) => ({ ...(await orig<object>()), approvalsOverTalk: () => overTalk.on }));
const store = new Map<string, string>();

const made: Array<{ title: string; opts: unknown }> = [];
const requestPermission = vi.fn(async () => 'granted');
let ctorThrows = false;
let lastInstance: { onclick: (() => void) | null; close: () => void } | null = null;
let visibility: 'visible' | 'hidden';
let listeners: Record<string, Array<() => void>>;
let doc: { title: string; visibilityState: string; hasFocus: () => boolean; addEventListener: (e: string, f: () => void) => void; removeEventListener: (e: string, f: () => void) => void };

function setup(permission: NotificationPermission | null, tauri = false) {
  class FakeNotification {
    static permission = permission;
    static requestPermission = requestPermission;
    onclick: (() => void) | null = null;
    close = vi.fn();
    constructor(title: string, opts?: unknown) {
      if (ctorThrows) throw new TypeError('Illegal constructor');
      made.push({ title, opts });
      lastInstance = this;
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
      (listeners[e] ??= []).push(f);
    },
    removeEventListener: (e, f) => {
      listeners[e] = (listeners[e] ?? []).filter((x) => x !== f);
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
    ctorThrows = false;
    lastInstance = null;
    overTalk.on = false;
    store.clear();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    });
    vi.stubGlobal('navigator', {});
  });
  afterEach(() => {
    // the module keeps the title flag between tests: end each one with the tab back in front
    visibility = 'visible';
    (listeners.visibilitychange ?? []).slice().forEach((f) => f());
    vi.unstubAllGlobals();
  });

  it('hidden + granted builds a Notification and flags the tab title', async () => {
    setup('granted');
    await notifyWhenAway('Answer ready', 'hi');
    expect(made).toEqual([{ title: 'Answer ready', opts: { body: 'hi', tag: 'pronis-answer' } }]);
    expect(doc.title).toBe('(1) Chat');
    visibility = 'visible';
    listeners.visibilitychange.slice().forEach((f) => f());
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

  it('asks once per browser, remembered across calls', () => {
    setup('default');
    askWebNotifyPermission();
    askWebNotifyPermission();
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });

  it('remembers the ask only after the prompt returns', async () => {
    setup('default');
    let answer!: (v: string) => void;
    requestPermission.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    askWebNotifyPermission();
    expect(store.size).toBe(0);
    answer('granted');
    await vi.waitFor(() => expect(store.size).toBe(1));
  });

  it('still asks when localStorage throws', () => {
    setup('default');
    vi.stubGlobal('localStorage', { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } });
    askWebNotifyPermission();
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });

  it('does not ask when asked before, not default, or in the Tauri shell', () => {
    store.set('notify-permission-asked', '1');
    setup('default');
    askWebNotifyPermission();
    store.clear();
    setup('denied');
    askWebNotifyPermission();
    setup('default', true);
    askWebNotifyPermission();
    expect(requestPermission).not.toHaveBeenCalled();
  });

  it('a rejected permission request does not escape', async () => {
    setup('default');
    // an unhandled rejection would fail the whole vitest run
    requestPermission.mockRejectedValueOnce(new Error('blocked'));
    expect(() => askWebNotifyPermission()).not.toThrow();
    await new Promise((r) => setTimeout(r, 0));
  });

  it('a throwing constructor does not crash and the title is still flagged', async () => {
    setup('granted');
    ctorThrows = true;
    await expect(notifyWhenAway('a', 'x')).resolves.toBeUndefined();
    expect(doc.title).toBe('(1) Chat');
  });

  it('click on a plain Notification focuses the window and closes it', async () => {
    setup('granted');
    const focus = vi.fn();
    (window as unknown as Record<string, unknown>).focus = focus;
    await notifyWhenAway('a', 'x');
    lastInstance!.onclick!();
    expect(focus).toHaveBeenCalled();
    expect(lastInstance!.close).toHaveBeenCalled();
  });

  it('uses the registration even when no worker controls the page yet', async () => {
    setup('granted');
    const showNotification = vi.fn(async () => {});
    vi.stubGlobal('navigator', {
      serviceWorker: { controller: null, getRegistration: async () => ({ active: {}, showNotification }) },
    });
    await notifyWhenAway('Answer ready', 'x');
    expect(showNotification).toHaveBeenCalledWith('Answer ready', { body: 'x', tag: 'pronis-answer', renotify: true });
    expect(made).toEqual([]);
  });

  it('a registration still installing (no active worker): plain Notification', async () => {
    setup('granted');
    const showNotification = vi.fn(async () => {});
    vi.stubGlobal('navigator', {
      serviceWorker: { controller: null, getRegistration: async () => ({ active: null, showNotification }) },
    });
    await notifyWhenAway('a', 'x');
    expect(showNotification).not.toHaveBeenCalled();
    expect(made.length).toBe(1);
  });

  it('no registration: plain Notification', async () => {
    setup('granted');
    vi.stubGlobal('navigator', { serviceWorker: { controller: null, getRegistration: async () => undefined } });
    await notifyWhenAway('a', 'x');
    expect(made.length).toBe(1);
  });

  it('a failing service worker call does not crash', async () => {
    setup('granted');
    vi.stubGlobal('navigator', {
      serviceWorker: { getRegistration: async () => { throw new Error('no sw'); } },
    });
    await expect(notifyWhenAway('a', 'x')).resolves.toBeUndefined();
  });

  it('no Notification API: the title flag is still set', async () => {
    setup(null);
    await notifyWhenAway('a', 'x');
    expect(doc.title).toBe('(1) Chat');
  });

  it('two listeners on visibilitychange both fire; ours restores the title', async () => {
    setup('granted');
    const other = vi.fn();
    doc.addEventListener('visibilitychange', other);
    await notifyWhenAway('a', 'x');
    visibility = 'visible';
    listeners.visibilitychange.slice().forEach((f) => f());
    expect(other).toHaveBeenCalled();
    expect(doc.title).toBe('Chat');
  });
});

describe('approval waiting notification', () => {
  beforeEach(() => {
    made.length = 0;
    visibility = 'hidden';
    listeners = {};
    overTalk.on = false;
    ctorThrows = false;
  });
  afterEach(() => {
    // the module keeps the title flag between tests: end each one with the tab back in front
    visibility = 'visible';
    (listeners.visibilitychange ?? []).slice().forEach((f) => f());
    vi.unstubAllGlobals();
  });

  it('streaming + hidden: fixed body, never the description', async () => {
    setup('granted');
    await notifyApprovalWaiting(true);
    expect(made).toEqual([
      { title: 'Approval needed', opts: { body: 'An action is waiting for your approval', tag: 'pronis-approval' } },
    ]);
  });

  it('not streaming: nothing', async () => {
    setup('granted');
    await notifyApprovalWaiting(false);
    expect(made).toEqual([]);
  });

  it('Tauri shell: nothing', async () => {
    setup('granted', true);
    await notifyApprovalWaiting(true);
    expect(made).toEqual([]);
  });

  it('owner web build (approvals over Talk): nothing, talkLive notifies', async () => {
    setup('granted');
    overTalk.on = true;
    await notifyApprovalWaiting(true);
    expect(made).toEqual([]);
  });

  it('the hook body: opens the dock and notifies once per fresh batch, not for seen rows', async () => {
    setup('granted');
    const openDock = vi.fn();
    const seen = new Set<string>(['a']);
    const row = (id: string) => ({ id }) as never;
    onFreshApprovals([row('a')], seen, true, openDock);
    expect(openDock).not.toHaveBeenCalled();
    onFreshApprovals([row('a'), row('b'), row('c')], seen, true, openDock);
    await vi.waitFor(() => expect(made.length).toBe(1));
    expect(openDock).toHaveBeenCalledWith('approvals');
    expect(seen.has('c')).toBe(true);
    onFreshApprovals([row('d')], seen, false, openDock);
    expect(openDock).toHaveBeenCalledTimes(1);
  });
});
