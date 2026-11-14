// On Android the shell's background listener notifies approvals (KeepAliveService.kt), because
// Chromium freezes a hidden page after ~5 min; the page must hand it the socket address and stay
// quiet itself, or an approval rings twice while the page still runs (2026-11-14).
import { afterEach, describe, expect, it, vi } from 'vitest';

const notifyWhenAway = vi.fn(async () => {});
let onFrame: (f: object) => void = () => {};
vi.mock('./answer-notify', () => ({ notifyWhenAway }));
vi.mock('./api', () => ({ getBase: () => 'https://door.example:18710' }));
vi.mock('./sources', () => ({ registry: { refresh: async () => {} } }));
vi.mock('./talk', async (orig) => ({
  ...(await orig<typeof import('./talk')>()),
  connectTalk: (_url: string, frame: (f: object) => void) => {
    onFrame = frame;
    return { send: () => true, close: () => {} };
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
