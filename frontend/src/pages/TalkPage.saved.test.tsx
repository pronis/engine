import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { initialTalk, type TalkState } from '../lib/talk';

const live = vi.hoisted(() => ({ value: null as unknown }));
vi.mock('../lib/talkLive', () => ({
  useTalkLive: () => live.value,
  sendTalk: () => true, startTalk: () => {}, answerApproval: () => true, leaveView: () => {},
}));

vi.hoisted(() => {
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import TalkPage from './TalkPage';

const saved = { id: 't1', at: new Date('2026-12-14T08:30:00').getTime(), messages: [{ id: 'm', role: 'user', content: 'asked last night' }] };
const page = (status: string, talk: Partial<TalkState> = {}) => {
  live.value = {
    talk: { ...initialTalk, talks: [{ id: 't1', title: 'Plan', updated: 'x', count: 1 }], current: 't1', saved, ...talk },
    status, reason: '',
  };
  return renderToStaticMarkup(<TalkPage />);
};

describe('the Talk page showing a saved copy', () => {
  it('shows the copy, and says it is a saved copy and from when, while the box is away', () => {
    const html = page('offline');
    expect(html).toContain('asked last night');
    expect(html).toMatch(/Saved copy from [^<]*08:30|Saved copy from [^<]*8:30/);
    expect(html).toContain('data-talk-saved');
  });

  it('says nothing of a copy once the box is live and has answered', () => {
    const html = page('live', { saved: null, messages: [{ id: 'm', role: 'user', content: 'from the box' }] });
    expect(html).toContain('from the box');
    expect(html).not.toContain('Saved copy');
  });

  it('cannot send into a copy', () => {
    expect(page('live')).toMatch(/<button[^>]*aria-label="Send"[^>]*disabled/);
  });
});
