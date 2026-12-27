import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { initialTalk } from '../lib/talk';
import { claimOpenFocus, resetOpenFocus, startPath } from '../lib/start-route';

const live = vi.hoisted(() => ({ value: null as unknown, phone: false }));
vi.mock('../lib/androidUpdate', () => ({ isAndroidApp: () => live.phone }));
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

  const show = (phone: boolean, owner: boolean) => {
    live.phone = phone;
    vi.stubEnv('VITE_OWNER_TALK', owner ? '1' : '');
    live.value = { talk: { ...initialTalk, talks: [{ id: 't1', title: 'Plan', updated: 'x', count: 0 }], current: 't1' }, status: 'live', reason: '' };
    return renderToStaticMarkup(<TalkPage />);
  };
  beforeEach(resetOpenFocus);
  afterEach(() => vi.unstubAllEnvs());

  it('puts the cursor in the message box on the owner phone build', () => {
    expect(show(true, true)).toMatch(/<textarea[^>]*autofocus/);
  });

  it('only the first Talk of the session takes the cursor, a return to Talk does not', () => {
    expect(show(true, true)).toMatch(/autofocus/);
    expect(show(true, true)).not.toMatch(/autofocus/);
  });

  it('web, desktop and the non-owner phone never steal focus', () => {
    expect(show(false, true)).not.toMatch(/autofocus/);
    expect(show(true, false)).not.toMatch(/autofocus/);
    expect(claimOpenFocus(false)).toBe(false);
  });
});
