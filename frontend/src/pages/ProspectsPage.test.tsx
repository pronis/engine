import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import type { Prospects } from '../lib/prospects';

// useSyncExternalStore has no server snapshot in the stores, so the page reads fixed states here.
const state = vi.hoisted(() => ({ value: null as unknown, status: 'live' }));
vi.mock('../lib/prospects', () => ({
  useProspects: () => state.value,
  loadProspects: () => {},
  answerSuggestion: () => true,
  showNews: () => {},
  starNews: () => true,
  NOTE_MAX: 300,
}));
vi.mock('../lib/talkLive', () => ({
  useTalkLive: () => ({ talk: {}, status: state.status, reason: '' }),
  startTalk: () => {},
}));

import ProspectsPage, { tabForKey } from './ProspectsPage';

const E1 = {
  id: 'e1', title: 'BruSec Meetup', url: 'https://b.example/brusec', date: '2999-01-01', start: '19:00',
  where: 'Brussels', cost: 'free', category: 'security', score: 8, why: 'A local security meetup you go to.',
  deadline: '2998-12-30', clash: 'Dentist',
};
const E2 = { id: 'e2', title: 'Jazz night', url: 'https://j.example/', date: '2999-01-02', start: null, where: 'Flagey', score: 6, why: 'Small live music.' };
const CLIP = { url: 'https://n.example/a', title: 'A patch for the bug', feed: 'https://feeds.example/rss', published: '2026-12-26T07:00:00Z', score: 8, why: 'It touches your stack.' };
const base: Prospects = {
  events: 'ready', pending: [], accepted: [], eventsNote: '',
  news: 'ready', newsRange: 'day', clippings: [], newsDay: '2026-12-26', newsToday: true, newsNote: '', starring: [], starFailed: null,
  answering: null, failed: null, note: '', keptAt: null, eventsKept: false,
};
const page = (over: Partial<Prospects>, status = 'live') => {
  state.value = { ...base, ...over };
  state.status = status;
  return renderToStaticMarkup(<ProspectsPage />);
};

describe('the Events and news page', () => {
  it('draws a card per suggestion with when, where, why, score and the clash, and both answers', () => {
    const html = page({ pending: [E1 as never], accepted: [E2 as never] });
    for (const t of ['BruSec Meetup', '19:00', 'Brussels', 'free', 'book by', 'Clashes with Dentist', 'A local security meetup you go to.', '8/10']) {
      expect(html).toContain(t);
    }
    expect(html).toContain('aria-label="Accept BruSec Meetup"');
    expect(html).toContain('aria-label="Refuse BruSec Meetup"');
    expect(html).toContain('href="https://b.example/brusec"');
    expect(html).toContain('Coming up');
    expect(html).toContain('Jazz night');
    expect(html).toContain('aria-label="Take back Jazz night"');
  });

  it('links only web addresses from a scraped event', () => {
    const html = page({ pending: [{ ...E1, url: 'javascript:alert(1)' } as never] });
    expect(html).not.toContain('javascript:');
    expect(html).toContain('BruSec Meetup');
  });

  it('holds every answer button while one answer is out, and shows a failure on its own card', () => {
    let html = page({ pending: [E1 as never, { ...E1, id: 'e3', title: 'Other' } as never], answering: 'e1' });
    expect(html.match(/<button[^>]*disabled=""[^>]*aria-label="(Accept|Refuse|Saving)/g)).toHaveLength(4);
    expect(html).toContain('aria-label="Saving BruSec Meetup"');
    expect(html).toContain('Saving');
    html = page({ pending: [E1 as never], failed: { id: 'e1', message: 'no such suggestion' } });
    expect(html).toMatch(/role="alert"[^>]*>[^<]*no such suggestion/);
  });

  it('lists the news with its source and date, each opening its link outside the app', () => {
    const html = page({ clippings: [CLIP as never] });
    expect(html).toContain('A patch for the bug');
    expect(html).toContain('feeds.example');
    expect(html).toContain('href="https://n.example/a"');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer"');
  });

  it('says how to switch the addon on when it is off', () => {
    const html = page({ events: 'off', news: 'off' });
    expect(html).toContain('Events and news is off on this box');
    expect(html).toContain('Marketplace');
  });

  it('says so when there is nothing, while loading, and when the box is away', () => {
    expect(page({})).toContain('No suggestions waiting');
    expect(page({})).toContain('No news graded yet');
    expect(page({ events: 'loading', news: 'loading' })).toContain('aria-busy="true"');
    const away = page({ events: 'unreachable', news: 'unreachable', note: 'The box did not answer.' }, 'offline');
    expect(away).toContain('The box did not answer.');
    expect(away).toContain('Try again');
  });

  it('opens on Events, with News behind its own tab, and hides the tabs when there is nothing to switch', () => {
    const html = page({ pending: [E1 as never], clippings: [CLIP as never] });
    expect(html).toMatch(/role="tablist"/);
    expect(html).toMatch(/role="tab"[^>]*aria-selected="true"[^>]*>Events</);
    expect(html).toMatch(/role="tab"[^>]*aria-selected="false"[^>]*>News</);
    expect(html).toMatch(/id="prospects-events"[^>]*>/);
    expect(html).not.toMatch(/id="prospects-events"[^>]*hidden/);
    expect(html).toMatch(/id="prospects-news"[^>]*hidden=""/);
    expect(html).toMatch(/Today(&#x27;|')s news/);
    expect(html).toMatch(/id="prospects-tab-events"[^>]*aria-controls="prospects-events"[^>]*tabindex="0"/);
    expect(html).toMatch(/id="prospects-tab-news"[^>]*aria-controls="prospects-news"[^>]*tabindex="-1"/);
    expect(html).toMatch(/id="prospects-events"[^>]*aria-labelledby="prospects-tab-events"/);
    expect(html).toMatch(/id="prospects-news"[^>]*aria-labelledby="prospects-tab-news"/);
    expect(html).toContain('1 waiting');
    expect(page({ clippings: [CLIP as never] })).not.toMatch(/\d+ waiting/);
    // A news day with nothing graded shows the empty note, not a "Today's news" heading above it.
    expect(page({})).not.toMatch(/Today(&#x27;|')s news/);
    // One half off, or the box away with lists already read: the tabs stay.
    expect(page({ events: 'off', clippings: [CLIP as never] })).toContain('role="tablist"');
    expect(page({ events: 'unreachable', news: 'unreachable', pending: [E1 as never] }, 'offline')).toContain('role="tablist"');
    expect(page({ events: 'off', news: 'off' })).not.toContain('role="tablist"');
    expect(page({ events: 'unreachable', news: 'unreachable' }, 'offline')).not.toContain('role="tablist"');
  });

  it('moves between the tabs with the arrow, Home and End keys, wrapping round', () => {
    expect(tabForKey('events', 'ArrowRight')).toBe('news');
    expect(tabForKey('news', 'ArrowRight')).toBe('events');
    expect(tabForKey('events', 'ArrowLeft')).toBe('news');
    expect(tabForKey('news', 'Home')).toBe('events');
    expect(tabForKey('events', 'End')).toBe('news');
    expect(tabForKey('events', 'Enter')).toBeNull();
    expect(tabForKey('events', 'constructor')).toBeNull();
  });

  it('shows the lists this phone kept, saying when, while the box is asked and while it is away', () => {
    const at = new Date(2026, 11, 27, 9, 5).getTime();
    const asking = page({ events: 'loading', news: 'loading', pending: [E1 as never], clippings: [CLIP as never], keptAt: at }, 'connecting');
    expect(asking).toContain('BruSec Meetup');
    expect(asking).not.toContain('Loading…');
    expect(asking).toMatch(/Kept at [^<]*, asking the box for the latest/);
    const away = page({ events: 'unreachable', news: 'unreachable', pending: [E1 as never], keptAt: at, note: 'The box is not connected.' }, 'offline');
    expect(away).toContain('BruSec Meetup');
    expect(away).toMatch(/Showing what this phone kept at /);
    expect(away).not.toContain('asking the box');
    expect(page({ pending: [E1 as never] })).not.toContain('Kept at');
  });

  it('holds the buttons when the box never answered even with the socket up, and labels a kept news day', () => {
    const html = page({ events: 'unreachable', news: 'unreachable', pending: [E1 as never], clippings: [CLIP as never], newsDay: '2026-12-20', newsToday: false, note: 'The box did not answer.' }, 'live');
    expect(html).toMatch(/<button type="button" disabled="" aria-label="Accept BruSec Meetup"/);
    expect(html).toContain('News from');
  });

  it('offers feedback on a card and an accepted event, and says what was said', () => {
    const html = page({ pending: [{ ...E1, feedback: { want: 'more', note: 'close by' } } as never], accepted: [E2 as never] });
    expect(html).toContain('aria-label="Feedback on BruSec Meetup"');
    expect(html).toContain('aria-label="Feedback on Jazz night"');
    expect(html).toContain('You said: More like this: close by');
  });

  it('draws a star only when the box knows stars, pressed when starred, and its failure on its own row', () => {
    expect(page({ clippings: [CLIP as never] })).not.toContain('aria-label="Star ');
    const html = page({ clippings: [{ ...CLIP, starred: true } as never], starFailed: { url: CLIP.url, message: 'not saved' } });
    expect(html).toMatch(/aria-pressed="true"[^>]*aria-label="Star A patch for the bug"/);
    expect(html).toMatch(/role="alert"[^>]*>not saved/);
    expect(page({ clippings: [{ ...CLIP, starred: false } as never] }, 'offline')).toMatch(/aria-disabled="true"[^>]*aria-label="Star /);
  });

  it('keeps the range buttons while the box is away, so another range can be left', () => {
    const html = page({ events: 'unreachable', news: 'unreachable', newsRange: 'week', note: 'gone' }, 'offline');
    expect(html).toMatch(/aria-pressed="true"[^>]*>Week</);
    expect(page({ newsRange: 'starred' })).toContain('Nothing starred yet');
  });

  it("holds the copy's cards after the box replied without its list, and says why", () => {
    const html = page({ events: 'ready', pending: [E1 as never], keptAt: Date.now(), eventsKept: true, eventsNote: 'store unreadable' });
    expect(html).toMatch(/<button type="button" disabled="" aria-label="Accept BruSec Meetup"/);
    expect(html).toContain('Answers wait until the box sends its list.');
  });
});
