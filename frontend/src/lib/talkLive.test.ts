// On Android the shell's background listener notifies approvals (KeepAliveService.kt), because
// Chromium freezes a hidden page after ~5 min; the page must hand it the socket address and stay
// quiet itself, or an approval rings twice while the page still runs (2026-11-14).
import { afterEach, describe, expect, it, vi } from 'vitest';

const notifyWhenAway = vi.fn(async () => {});
let onFrame: (f: object) => void = () => {};
const sent: object[] = [];
vi.mock('./answer-notify', () => ({ notifyWhenAway, ANSWER_READY_TITLE: 'Answer ready' }));
vi.mock('./api', () => ({ getBase: () => 'https://door.example:18710' }));
vi.mock('./sources', () => ({ registry: { refresh: async () => {} } }));
const pushNotification = vi.fn();
vi.mock('./store', () => ({ useAppStore: { getState: () => ({ pushNotification }) } }));
vi.mock('./talk', async (orig) => ({
  ...(await orig<typeof import('./talk')>()),
  connectTalk: (_url: string, frame: (f: object) => void) => {
    onFrame = frame;
    return { send: (f: object) => { sent.push(f); return true; }, close: () => {} };
  },
}));

const pendingFrame = {
  type: 'ACTIVITY_SNAPSHOT', messageId: 'approval-a1', activityType: 'approval',
  content: { status: 'pending', payload: { tool: 'shell_exec', agent: 'coder' } },
};

describe('startTalk and the Android background listener', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
    notifyWhenAway.mockClear();
  });

  it('hands the socket address to HaiKeepAlive and leaves approvals to it', async () => {
    const start = vi.fn();
    vi.stubGlobal('window', { HaiKeepAlive: { start } });
    const { startTalk } = await import('./talkLive');
    startTalk();
    expect(start).toHaveBeenCalledWith('wss://door.example:18710/talk');
    onFrame(pendingFrame);
    expect(notifyWhenAway).not.toHaveBeenCalled();
  });

  it('notifies from the page where no shell listener exists', async () => {
    vi.stubGlobal('window', {});
    const { startTalk } = await import('./talkLive');
    startTalk();
    onFrame(pendingFrame);
    expect(notifyWhenAway).toHaveBeenCalledWith('Approval waiting', 'shell_exec · coder');
  });
});

// The owner asks from his phone and leaves the app or the page; the answer is told once, where he
// will see it: never while Talk is on screen, never for a turn asked elsewhere (the cockpit).
describe('an answer told when it arrives unseen', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
    notifyWhenAway.mockClear();
    pushNotification.mockClear();
  });

  const talkList = { type: 'CUSTOM', name: 'talk.list', value: { current: 't1', talks: [{ id: 't1', title: 'Plan the week', updated: '', count: 2 }] } };
  const turn = (on: boolean) => ({ type: 'STATE_DELTA', delta: [{ op: 'add', path: '/chat_turn', value: on }] });

  async function ask(page: { hidden: boolean; path: string; listener?: object }, fromHere = true) {
    vi.stubGlobal('window', { location: { pathname: page.path }, ...(page.listener ? { HaiKeepAlive: page.listener } : {}) });
    vi.stubGlobal('document', { visibilityState: page.hidden ? 'hidden' : 'visible' });
    const { startTalk, sendTalk } = await import('./talkLive');
    startTalk();
    onFrame(talkList);
    if (fromHere) sendTalk({ type: 'chat', messages: [{ role: 'user', content: 'What time is it?' }] });
    onFrame(turn(true));
    onFrame(turn(false));
    await new Promise((r) => setTimeout(r, 0));
  }

  it('says nothing while Talk is on screen', async () => {
    await ask({ hidden: false, path: '/talk' });
    expect(notifyWhenAway).not.toHaveBeenCalled();
    expect(pushNotification).not.toHaveBeenCalled();
  });

  it('puts it in the app notifications on another page, with the talk name', async () => {
    await ask({ hidden: false, path: '/settings' });
    expect(pushNotification).toHaveBeenCalledTimes(1);
    expect(pushNotification.mock.calls[0][0]).toMatchObject({ source: 'answer', talk: 'Plan the week' });
    expect(notifyWhenAway).not.toHaveBeenCalled();
  });

  it('leaves the app in the background to the Android listener, which it tells a question was asked', async () => {
    const listener = { start: vi.fn(), asked: vi.fn() };
    await ask({ hidden: true, path: '/talk', listener });
    expect(listener.asked).toHaveBeenCalledTimes(1);
    expect(notifyWhenAway).not.toHaveBeenCalled();
    expect(pushNotification).not.toHaveBeenCalled();
  });

  it('notifies from the page in the background where no listener exists', async () => {
    await ask({ hidden: true, path: '/talk' });
    expect(notifyWhenAway).toHaveBeenCalledWith('Answer ready', 'Plan the week');
  });

  it('says nothing about a turn asked elsewhere', async () => {
    await ask({ hidden: false, path: '/settings' }, false);
    await ask({ hidden: true, path: '/talk' }, false);
    expect(notifyWhenAway).not.toHaveBeenCalled();
    expect(pushNotification).not.toHaveBeenCalled();
  });
});

// The page reading a talk an @jarvis turn writes asks the box for it again on each new step.
describe('the socket reopens a talk @jarvis is writing', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); sent.length = 0; });
  const row = (steps: number) => ({ id: 'A', title: 'A', updated: 'x', count: 4, answering: true, steps });
  const list = (steps: number, view = false) => ({
    type: 'CUSTOM', name: 'talk.list',
    value: { current: 'live', talks: [row(steps)], ...(view ? { view: { id: 'A', messages: [] } } : {}) },
  });

  it('sends talk.open once per change of steps and none when the list repeats', async () => {
    sent.length = 0;
    vi.stubGlobal('window', {});
    const { startTalk } = await import('./talkLive');
    startTalk();
    onFrame(list(1, true));
    onFrame(list(1));
    onFrame(list(2));
    onFrame(list(2));
    onFrame(list(3));
    expect(sent).toEqual([{ type: 'talk.open', id: 'A' }, { type: 'talk.open', id: 'A' }]);
  });
});
