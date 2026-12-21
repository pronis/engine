// One door's Talk session: the socket follows the door, and stopping leaves nothing behind (the
// Android listener, the told ids, the asked flag), so a later yes starts clean.
import { afterEach, describe, expect, it, vi } from 'vitest';

const notifyWhenAway = vi.fn(async () => {});
const opened: string[] = [];
const closed = vi.fn();
let onFrame: (f: object) => void = () => {};
vi.mock('./answer-notify', () => ({ notifyWhenAway, ANSWER_READY_TITLE: 'Answer ready' }));
vi.mock('./api', () => ({ getBase: () => 'https://door.example/agent', getApiKey: () => 'token-one' }));
vi.mock('./sources', () => ({ registry: { refresh: async () => {} } }));
vi.mock('./store', () => ({ useAppStore: { getState: () => ({ pushNotification: vi.fn() }) } }));
vi.mock('./talk', async (orig) => ({
  ...(await orig<typeof import('./talk')>()),
  connectTalk: (url: string, frame: (f: object) => void) => {
    opened.push(url);
    onFrame = frame;
    return { send: () => true, close: closed };
  },
}));

const pending = {
  type: 'ACTIVITY_SNAPSHOT', messageId: 'approval-a1', activityType: 'approval',
  content: { status: 'pending', payload: { tool: 'shell_exec', agent: 'coder' } },
};

describe('a Talk session', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
    opened.length = 0;
    closed.mockClear();
    notifyWhenAway.mockClear();
  });

  it('stopTalk stops the Android background listener', async () => {
    const stop = vi.fn();
    vi.stubGlobal('window', { HaiKeepAlive: { start: vi.fn(), stop } });
    const { startTalk, stopTalk } = await import('./talkLive');
    startTalk('https://a.example/agent');
    stopTalk();
    expect(stop).toHaveBeenCalledTimes(1);
    expect(closed).toHaveBeenCalledTimes(1);
  });

  it('stopTalk works where no shell listener exists, or an older one without stop', async () => {
    vi.stubGlobal('window', { HaiKeepAlive: { start: vi.fn() } });
    const { startTalk, stopTalk } = await import('./talkLive');
    startTalk('https://a.example/agent');
    expect(() => stopTalk()).not.toThrow();
  });

  it('a later yes tells an approval again: stopTalk forgets what was told', async () => {
    vi.stubGlobal('window', {});
    const { startTalk, stopTalk } = await import('./talkLive');
    startTalk('https://a.example/agent');
    onFrame(pending);
    expect(notifyWhenAway).toHaveBeenCalledTimes(1);
    stopTalk();
    startTalk('https://a.example/agent');
    onFrame(pending);
    expect(notifyWhenAway).toHaveBeenCalledTimes(2);
  });

  it('the same door keeps its socket; another door closes the old one and opens its own', async () => {
    vi.stubGlobal('window', {});
    const { startTalk } = await import('./talkLive');
    startTalk('https://a.example/agent');
    startTalk('https://a.example/agent');
    startTalk();
    expect(opened).toEqual(['wss://a.example/talk']);
    startTalk('https://b.example/agent');
    expect(closed).toHaveBeenCalledTimes(1);
    expect(opened).toEqual(['wss://a.example/talk', 'wss://b.example/talk']);
  });
});
