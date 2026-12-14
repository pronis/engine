import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { initialTalk, reduce, type Frame } from '../lib/talk';

const live = vi.hoisted(() => ({ value: null as unknown, sent: [] as unknown[] }));
vi.mock('../lib/talkLive', () => ({
  useTalkLive: () => live.value,
  sendTalk: (f: unknown) => { live.sent.push(f); return true; },
  startTalk: () => {}, answerApproval: () => true, leaveView: () => {},
}));
// A server render never runs effects; running them in place shows what the page would send on screen.
vi.mock('react', async (orig) => ({ ...(await orig<typeof import('react')>()), useEffect: (f: () => void) => { f(); } }));

vi.hoisted(() => {
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import TalkPage from './TalkPage';

const row = (id: string, rest: Frame = {}) => ({ id, title: id, updated: 'x', count: 4, ...rest });
const view = { id: 'A', messages: [{ id: 'x', role: 'user', content: 'asked in the room' }] };
const page = (talks: Frame[], replying = false) => {
  const talk = reduce(initialTalk, { type: 'CUSTOM', name: 'talk.list', value: { current: 'live', talks, view } });
  live.value = { talk: { ...talk, replying }, status: 'live', reason: '' };
  return renderToStaticMarkup(<TalkPage />);
};

beforeEach(() => { live.sent.length = 0; });

// talk.open switches the box's one live talk, the cockpit's too: the phone never does that on its own.
describe('the Talk page reading a talk while the box moves on', () => {
  it('does not open the talk (which would switch the cockpit) when the @jarvis turn ends', () => {
    const html = page([row('live'), row('A')]);
    expect(live.sent).toEqual([]);
    expect(html).toContain('asked in the room');
    expect(html).toContain('tap this talk in the list to open it');
  });
});
