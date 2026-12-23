// On Android the shell's background listener notifies approvals (KeepAliveService.kt), because
// Chromium freezes a hidden page after ~5 min; the page must hand it the socket address and stay
// quiet itself, or an approval rings twice while the page still runs (2026-11-14).
import { afterEach, describe, expect, it, vi } from 'vitest';

const notifyWhenAway = vi.fn(async () => {});
let onFrame: (f: object) => void = () => {};
const sent: object[] = [];
vi.mock('./answer-notify', () => ({ notifyWhenAway, ANSWER_READY_TITLE: 'Answer ready' }));
vi.mock('./api', () => ({ getBase: () => 'https://door.example:18710', getApiKey: () => 'token-one' }));
vi.mock('./ownerGate', () => ({ approvalsOverTalk: () => true }));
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

  it('tells a Claude Code question by its label once, and leaves it to HaiKeepAlive where that exists', async () => {
    const ask = { type: 'CUSTOM', name: 'question.open', value: { id: 'question-s1', label: 'claude-9 asks you a question' } };
    vi.stubGlobal('window', {});
    const { startTalk } = await import('./talkLive');
    startTalk();
    onFrame(ask);
    expect(notifyWhenAway.mock.calls).toEqual([['Question waiting', 'claude-9 asks you a question', 'pronis-approval']]);
    // A snapshot listing what is already told does not ring it again.
    onFrame({ type: 'CUSTOM', name: 'question.snapshot', value: { questions: [ask.value] } });
    expect(notifyWhenAway).toHaveBeenCalledTimes(1);
    // The same session asks again after answering: its id is the same, and it rings again.
    onFrame({ type: 'CUSTOM', name: 'question.closed', value: { id: 'question-s1' } });
    onFrame(ask);
    expect(notifyWhenAway).toHaveBeenCalledTimes(2);
    // Or asks again with no close in between (the last one was cancelled with Esc): it rings again too.
    onFrame(ask);
    expect(notifyWhenAway).toHaveBeenCalledTimes(3);
    vi.resetModules();
    notifyWhenAway.mockClear();
    vi.stubGlobal('window', { HaiKeepAlive: { start: vi.fn() } });
    const again = await import('./talkLive');
    again.startTalk();
    onFrame(ask);
    expect(notifyWhenAway).not.toHaveBeenCalled();
  });

  it('notifies from the page where no shell listener exists', async () => {
    vi.stubGlobal('window', {});
    const { startTalk } = await import('./talkLive');
    startTalk();
    onFrame(pendingFrame);
    expect(notifyWhenAway).toHaveBeenCalledWith('Approval waiting', 'shell_exec · coder', 'pronis-approval');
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

// The phone keeps a copy of the talks (talkCopy.ts): shown at once on open and on a switch, written
// when a list arrives or a turn ends, replaced by what the box says.
describe('the phone\'s saved copy of the talks', () => {
  const store: Record<string, string> = {};
  const fakeStorage = {
    getItem: (k: string) => (k in store ? store[k] : null),
    setItem: vi.fn((k: string, v: string) => { store[k] = v; }),
    removeItem: (k: string) => { delete store[k]; },
  };
  const row = (id: string) => ({ id, title: id, updated: '2026-12-14', count: 2 });
  const list = (current: string, talks = [row('t1'), row('t2')]) => ({ type: 'CUSTOM', name: 'talk.list', value: { current, talks } });
  const thread = (...texts: string[]) => ({ type: 'MESSAGES_SNAPSHOT', threadId: 's', messages: texts.map((content, i) => ({ id: `m${i}`, role: i % 2 ? 'assistant' : 'user', content })) });

  async function boot() {
    vi.stubGlobal('window', { location: { pathname: '/talk' } });
    vi.stubGlobal('document', { visibilityState: 'visible' });
    vi.stubGlobal('localStorage', fakeStorage);
    const mod = await import('./talkLive');
    mod.startTalk();
    return mod;
  }

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
    for (const k of Object.keys(store)) delete store[k];
    fakeStorage.setItem.mockClear();
    sent.length = 0;
  });

  it('writes on a list and at a turn end, never per streamed token', async () => {
    await boot();
    onFrame(thread('hello', 'hi there'));
    onFrame(list('t1'));
    expect(fakeStorage.setItem).toHaveBeenCalledTimes(1);
    onFrame({ type: 'STATE_DELTA', delta: [{ op: 'add', path: '/chat_turn', value: true }] });
    onFrame({ type: 'TEXT_MESSAGE_START', messageId: 'a9', role: 'assistant' });
    for (let i = 0; i < 30; i++) onFrame({ type: 'TEXT_MESSAGE_CONTENT', messageId: 'a9', delta: 'w ' });
    onFrame({ type: 'TEXT_MESSAGE_END', messageId: 'a9' });
    expect(fakeStorage.setItem).toHaveBeenCalledTimes(1);
    onFrame({ type: 'STATE_DELTA', delta: [{ op: 'add', path: '/chat_turn', value: false }] });
    expect(fakeStorage.setItem).toHaveBeenCalledTimes(2);
    const key = Object.keys(store)[0];
    expect(key).not.toContain('token-one');
    const saved = JSON.parse(store[key]).threads.t1.messages;
    expect(saved[saved.length - 1].content).toMatch(/^w w w/);
  });

  it('a second box (another token) starts with nothing of the first box\'s talks', async () => {
    await boot();
    onFrame(thread('hello', 'hi there'));
    onFrame(list('t1'));
    const key = Object.keys(store)[0];
    expect(key).toBeDefined();
    vi.resetModules();
    vi.doMock('./api', () => ({ getBase: () => 'https://door.example:18710', getApiKey: () => 'token-two' }));
    const other = await boot();
    expect(other.currentTalk().talk.talks).toEqual([]);
    expect(other.currentTalk().talk.saved).toBeNull();
    vi.doMock('./api', () => ({ getBase: () => 'https://door.example:18710', getApiKey: () => 'token-one' }));
  });

  it('starts from the saved copy and the box replaces it', async () => {
    await boot();
    onFrame(thread('hello', 'hi there'));
    onFrame(list('t1'));
    vi.resetModules();
    const m = await boot();
    expect(m.currentTalk().talk.talks.map((t) => t.id)).toEqual(['t1', 't2']);
    expect(m.currentTalk().talk.saved?.messages.map((x) => x.content)).toEqual(['hello', 'hi there']);
    onFrame(thread('hello', 'hi there', 'and more'));
    expect(m.currentTalk().talk.saved).toBeNull();
    expect(m.currentTalk().talk.messages).toHaveLength(3);
  });

  it('shows a saved talk the moment it is opened, even with the box away', async () => {
    const m = await boot();
    onFrame(thread('one'));
    onFrame(list('t1'));
    onFrame(thread('two'));
    onFrame(list('t2'));
    m.sendTalk({ type: 'talk.open', id: 't1' });
    expect(sent[sent.length - 1]).toEqual({ type: 'talk.open', id: 't1' });
    expect(m.currentTalk().talk.saved?.messages.map((x) => x.content)).toEqual(['one']);
  });

  it('choosing the live talk leaves another talk\'s saved copy: the live talk shows, its own copy offline', async () => {
    const m = await boot();
    onFrame(thread('one'));
    onFrame(list('t1'));
    onFrame(thread('two'));
    onFrame(list('t2'));
    m.sendTalk({ type: 'talk.open', id: 't1' });
    expect(m.currentTalk().talk.saved?.id).toBe('t1');
    m.leaveView();
    const { talk } = m.currentTalk();
    expect(talk.saved).toMatchObject({ id: 't2' });
    expect(talk.saved?.messages.map((x) => x.content)).toEqual(['two']);
  });

  it('a start removes the copy an old token left, and nothing else', async () => {
    store['oj-talk-copy-v1:deadbeef'] = '{}';
    store['oj-settings'] = '{}';
    Object.assign(fakeStorage, { get length() { return Object.keys(store).length; }, key: (i: number) => Object.keys(store)[i] ?? null });
    await boot();
    expect(Object.keys(store)).toEqual(['oj-settings']);
  });

  it('a corrupt stored copy is dropped and the app starts empty', async () => {
    const b = await import('./talkCopy');
    store[b.copyKey('https://door.example:18710', 'token-one')] = '{"v":1,"talks":"nope"}';
    const m = await boot();
    expect(m.currentTalk().talk.talks).toEqual([]);
    expect(Object.keys(store)).toEqual([]);
  });
});
