import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { initialTalk } from '../lib/talk';
import { startPath } from '../lib/start-route';

const live = vi.hoisted(() => ({ value: null as unknown }));
vi.mock('../lib/talkLive', () => ({
  useTalkLive: () => live.value,
  sendTalk: () => true, startTalk: () => {}, answerApproval: () => true, leaveView: () => {},
}));
vi.hoisted(() => {
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import TalkPage from './TalkPage';

// "Talking to the box as easily as a message": the owner build starts on Talk (start-route), the
// live talk is the one shown, and the message box takes the cursor as the page mounts.
describe('opening the app', () => {
  it('starts on Talk in the owner build, and only there', () => {
    expect(startPath(true, '/')).toBe('/talk');
    expect(startPath(false, '/')).toBeNull();
  });

  it('puts the cursor in the message box', () => {
    live.value = { talk: { ...initialTalk, talks: [{ id: 't1', title: 'Plan', updated: 'x', count: 0 }], current: 't1' }, status: 'live', reason: '' };
    expect(renderToStaticMarkup(<TalkPage />)).toMatch(/<textarea[^>]*autofocus/);
  });
});
