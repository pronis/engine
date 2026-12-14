import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { initialTalk, reduce, type Frame } from '../lib/talk';

// useSyncExternalStore has no server snapshot in talkLive, so the page reads a fixed state here.
const live = vi.hoisted(() => ({ value: null as unknown }));
vi.mock('../lib/talkLive', () => ({
  useTalkLive: () => live.value,
  sendTalk: () => true, startTalk: () => {}, answerApproval: () => true, leaveView: () => {},
}));

vi.hoisted(() => {
  // the store a message bubble reads builds at import; this suite runs in node
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import TalkPage from './TalkPage';

const list = (talks: Frame[], rest: Frame = {}): Frame => ({
  type: 'CUSTOM', name: 'talk.list', value: { current: 'live', talks, ...rest },
});
const row = (id: string, rest: Frame = {}) => ({ id, title: id, updated: 'x', count: 4, ...rest });
const page = (frame: Frame) => {
  live.value = { talk: reduce(initialTalk, frame), status: 'live', reason: '' };
  return renderToStaticMarkup(<TalkPage />);
};
const view = { id: 'A', messages: [{ id: 'x', role: 'user', content: 'asked in the room' }] };

describe('the Talk page on a talk an @jarvis turn is writing', () => {
  it('reads Stop, says it is answering and holds the pending reply', () => {
    const html = page(list([row('live'), row('A', { answering: true, steps: 2 })], { view }));
    expect(html).toContain('aria-label="Stop"');
    expect(html).toContain('Still answering this chat message');
    expect(html).toContain('asked in the room');
    expect(html).toMatch(/class="group mb-6"/);
  });

  it('reads Send again once the row is no longer answering', () => {
    const html = page(list([row('live'), row('A')], { view }));
    expect(html).toContain('aria-label="Send"');
    expect(html).not.toContain('Still answering');
    expect(html).toContain('Reading.');
  });

  it('reads Send in an ordinary talk', () => {
    expect(page(list([row('live')]))).toContain('aria-label="Send"');
  });
});
