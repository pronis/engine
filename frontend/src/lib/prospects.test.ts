// The Events and news page's data, end to end through the real Talk socket code: talkLive and
// connectTalk run as shipped, and a fake box behind a fake WebSocket answers each frame the way
// surface does with the prospects addon's handlers (prospects/surface_tests/test_handlers.py).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./answer-notify', () => ({ notifyWhenAway: async () => {}, ANSWER_READY_TITLE: 'Answer ready' }));
const auth = vi.hoisted(() => ({ token: 'token-one' }));
vi.mock('./api', () => ({ getBase: () => 'https://door.example/agent', getApiKey: () => auth.token }));
vi.mock('./ownerGate', () => ({ approvalsOverTalk: () => true }));
vi.mock('./sources', () => ({ registry: { refresh: async () => {} } }));
vi.mock('./store', () => ({ useAppStore: { getState: () => ({ pushNotification: () => {} }) } }));

type Frame = Record<string, unknown>;

class FakeSocket {
  static all: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 0;
  sent: Frame[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(s: string) {
    const frame = JSON.parse(s) as Frame;
    this.sent.push(frame);
    box.answer?.(this, frame);
  }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  say(frame: Frame) { this.onmessage?.({ data: JSON.stringify(frame) }); }
}

// What store.read hands back for the handler test's SUGGESTED store: ids folded in, a null start
// kept, the calendar clash added by core.apply_calendar.
const E1 = {
  id: 'e1', title: 'BruSec Meetup', url: 'https://b.example/brusec', date: '2999-01-01', start: '19:00', end: '21:00',
  where: 'Brussels', cost: 'free', category: 'security', score: 8, why: 'A local security meetup you go to.',
  status: 'pending', found: '2026-12-20T08:00:00+00:00', clash: 'Dentist',
};
const E2 = {
  id: 'e2', title: 'Jazz night', url: 'https://j.example/', date: '2999-01-02', start: null, end: null,
  where: 'Flagey', score: 6, why: 'Small live music.', status: 'accepted',
};
const NEWS = {
  items: [], total: 3, feeds: [],
  drawer: { day: '2026-12-26', today: true, items: [
    { url: 'https://n.example/a', title: 'A patch for the bug', feed: 'https://feeds.example/rss', published: '2026-12-26T07:00:00Z',
      graded: '2026-12-26', score: 8, why: 'It touches your stack.', kept: true, same_as: '' },
  ] },
};
const custom = (name: string, value: unknown) => ({ type: 'CUSTOM', threadId: 's', timestamp: 1, name, value });

// The box: null leaves a frame unanswered (an older door drops it).
const box: { answer: ((ws: FakeSocket, f: Frame) => void) | null } = { answer: null };
let store: Record<string, typeof E1 | typeof E2>;
const read = () => ({
  pending: Object.values(store).filter((e) => e.status === 'pending'),
  accepted: Object.values(store).filter((e) => e.status === 'accepted'),
});
const surface = (ws: FakeSocket, f: Frame) => {
  if (f.type === 'prospects.suggestions') ws.say(custom('prospects.read', read()));
  else if (f.type === 'prospects.news') ws.say(custom('prospects.news', NEWS));
  else if (f.type === 'prospects.answer') {
    const e = store[String(f.id)];
    if (!e) return ws.say(custom('prospects.read', { error: 'no such suggestion' }));
    store[String(f.id)] = { ...e, ...(f.status ? { status: f.status } : {}), ...(f.feedback ? { feedback: f.feedback } : {}) } as typeof E1;
    ws.say(custom('prospects.read', read()));
  }
};

async function boot() {
  const live = await import('./talkLive');
  const prospects = await import('./prospects');
  live.startTalk();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.say({ type: 'STATE_SNAPSHOT', snapshot: {} });
  return { live, prospects, ws };
}

describe('the Events and news page over the Talk socket', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.all = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('window', { location: { pathname: '/events' } });
    store = { e1: { ...E1 }, e2: { ...E2 } };
    box.answer = surface;
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('lists the suggestions and the news, accepts one, and the card moves to the accepted list', async () => {
    const { live, prospects, ws } = await boot();
    prospects.loadProspects();
    let s = prospects.currentProspects();
    expect(s.events).toBe('ready');
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    expect(s.pending[0]).toMatchObject({ where: 'Brussels', clash: 'Dentist', why: 'A local security meetup you go to.' });
    expect(s.accepted.map((e) => e.id)).toEqual(['e2']);
    expect(s.news).toBe('ready');
    expect(s.clippings.map((c) => c.title)).toEqual(['A patch for the bug']);

    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
    expect(ws.sent.filter((f) => f.type === 'prospects.answer')).toEqual([{ type: 'prospects.answer', id: 'e1', status: 'accepted' }]);
    s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.failed).toBeNull();
    expect(s.pending).toEqual([]);
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
    // None of it reached the Talk thread, where a stray frame reads as an error.
    expect(live.currentTalk().talk.error).toBeFalsy();
  });

  it('takes one answer at a time: a second press while the first is out sends nothing', async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = null;
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
    expect(prospects.currentProspects().answering).toBe('e1');
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(false);
    expect(prospects.answerSuggestion('e1', 'refused')).toBe(false);
    expect(ws.sent.filter((f) => f.type === 'prospects.answer')).toHaveLength(1);
  });

  it('shows a refused answer on its card and keeps the list', async () => {
    const { prospects } = await boot();
    prospects.loadProspects();
    delete store.e1; // answered elsewhere and gone from the store meanwhile
    prospects.answerSuggestion('e1', 'refused');
    const s = prospects.currentProspects();
    expect(s.failed).toEqual({ id: 'e1', message: 'no such suggestion' });
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    expect(s.answering).toBeNull();
  });

  it('says the addon is off when the box refuses its kinds', async () => {
    // A box without the addon: no handler, so the default owner rule refuses the phone.
    box.answer = (ws, f) => {
      if (String(f.type).startsWith('prospects.')) ws.say(custom('refused', { type: f.type, error: `principal 'phone' may not send '${String(f.type)}'` }));
    };
    const { live, prospects } = await boot();
    prospects.loadProspects();
    const s = prospects.currentProspects();
    expect(s.events).toBe('off');
    expect(s.news).toBe('off');
    expect(live.currentTalk().talk.error).toBeFalsy();
  });

  it('a Talk refusal still reaches the Talk page', async () => {
    const { live, ws } = await boot();
    await import('./prospects');
    ws.say(custom('refused', { type: 'talk.delete', error: 'no' }));
    expect(live.currentTalk().talk.error).toBe('no');
  });

  it('says the box did not answer when an older door drops the frames, and an answer gives up too', async () => {
    const { prospects } = await boot();
    box.answer = null;
    prospects.loadProspects();
    expect(prospects.currentProspects().events).toBe('loading');
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    let s = prospects.currentProspects();
    expect(s.events).toBe('unreachable');
    expect(s.news).toBe('unreachable');
    expect(s.note).toMatch(/did not answer/);

    box.answer = surface;
    prospects.loadProspects();
    box.answer = null;
    prospects.answerSuggestion('e1', 'accepted');
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.failed?.id).toBe('e1');
  });

  it("a list read still out when an answer goes is answered first, and only the answer's reply ends the save", async () => {
    const { prospects, ws } = await boot();
    const queue: Frame[] = [];
    box.answer = (_, f) => { queue.push(f); };
    prospects.loadProspects();
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS); // the read gave up, so the buttons are back
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
    const reply = () => surface(ws, queue.shift() as Frame);
    reply(); // the old list, read before the answer
    expect(prospects.currentProspects().answering).toBe('e1');
    reply(); // the news
    reply(); // the answer
    const s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
  });

  it("a read after an answer gave up clears the card's warning", async () => {
    const { prospects } = await boot();
    prospects.loadProspects();
    box.answer = null;
    prospects.answerSuggestion('e1', 'accepted');
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    expect(prospects.currentProspects().failed?.id).toBe('e1');
    box.answer = surface;
    prospects.loadProspects();
    expect(prospects.currentProspects().failed).toBeNull();
  });

  it("keeps the socket's own reason when it drops with a read out", async () => {
    const { prospects, ws } = await boot();
    box.answer = null;
    prospects.loadProspects();
    ws.readyState = 3;
    ws.onclose?.({ code: 1006, reason: '' });
    prospects.loadProspects();
    const note = prospects.currentProspects().note;
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    expect(prospects.currentProspects().note).toBe(note);
    expect(note).not.toMatch(/older release/);
  });

  it('a read lost before the next load is not counted against a later answer', async () => {
    const { prospects } = await boot();
    box.answer = null;
    prospects.loadProspects(); // dropped: an old door, or a socket that lost it
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    box.answer = surface;
    prospects.loadProspects();
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
    const s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
  });

  it("a lost read's late reply, after the next load sent its own read, is not taken for an answer's reply", async () => {
    const { prospects, ws } = await boot();
    const queue: Frame[] = [];
    box.answer = (_, f) => { queue.push(f); };
    prospects.loadProspects();
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS); // the read gave up, its reply is still on the way
    prospects.loadProspects();
    const sentReads = ws.sent.filter((f) => f.type === 'prospects.suggestions');
    expect(sentReads).toHaveLength(2);
    ws.say(custom('prospects.read', read())); // the first read's late reply
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
    ws.say(custom('prospects.read', read())); // the second read's reply: the old list, not the answer's
    expect(prospects.currentProspects().answering).toBe('e1');
    store.e1 = { ...E1, status: 'accepted' } as typeof E1;
    ws.say(custom('prospects.read', read())); // the answer's reply
    const s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
  });

  it('takes an undone accept back even when the calendar already holds that event and hides it', async () => {
    const { prospects } = await boot();
    prospects.loadProspects();
    box.answer = (ws, f) => {
      if (f.type !== 'prospects.answer') return surface(ws, f);
      store.e2 = { ...E2, status: 'pending' } as typeof E2;
      // core.apply_calendar drops a pending card whose title the calendar holds that day
      ws.say(custom('prospects.read', { pending: [], accepted: [] }));
    };
    expect(prospects.answerSuggestion('e2', 'pending')).toBe(true);
    const s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.failed).toBeNull();
  });

  it('while an undo is out, a read still showing the card accepted, or an error with empty lists, is not its reply', async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = (_, f) => { if (f.type !== 'prospects.answer') surface(ws, f); };
    expect(prospects.answerSuggestion('e2', 'pending')).toBe(true);
    ws.say(custom('prospects.read', read())); // an older read: e2 still accepted
    expect(prospects.currentProspects().answering).toBe('e2');
    ws.say(custom('prospects.read', { error: 'store unreadable', pending: [], accepted: [] }));
    expect(prospects.currentProspects().answering).toBe('e2');
  });

  it('while a refuse is out, an error reply with empty lists is not its reply', async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = (_, f) => { if (f.type !== 'prospects.answer') surface(ws, f); };
    expect(prospects.answerSuggestion('e1', 'refused')).toBe(true);
    ws.say(custom('prospects.read', { error: 'store unreadable', pending: [], accepted: [] }));
    expect(prospects.currentProspects().answering).toBe('e1');
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    expect(prospects.currentProspects().failed?.id).toBe('e1');
  });

  it("forgets the last box's lists when the Talk session ends", async () => {
    const { live, prospects } = await boot();
    prospects.loadProspects();
    expect(prospects.currentProspects().pending).toHaveLength(1);
    live.stopTalk();
    const s = prospects.currentProspects();
    expect(s.pending).toEqual([]);
    expect(s.clippings).toEqual([]);
    expect(s.events).toBe('loading');
  });

  it('is unreachable at once with the socket down, and an answer is not sent', async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    ws.readyState = 3;
    ws.onclose?.({ code: 1006, reason: '' });
    prospects.loadProspects();
    expect(prospects.currentProspects().events).toBe('unreachable');
    // What was read before stays on screen while the box is away.
    expect(prospects.currentProspects().pending.map((e) => e.id)).toEqual(['e1']);
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(false);
    expect(prospects.currentProspects().failed?.id).toBe('e1');
  });
});

// The box with stars and ranges, as panel.news and panel.star answer them.
const clip = (url: string, starred: boolean) => ({ ...NEWS.drawer.items[0], url, title: url, starred });
const ranged = (starred: Set<string>) => (ws: FakeSocket, f: Frame) => {
  const urls: Record<string, string[]> = { day: ['a'], week: ['b', 'a'], month: ['c', 'b', 'a'], starred: [...starred] };
  if (f.type === 'prospects.news') {
    const range = String(f.range ?? 'day');
    ws.say(custom('prospects.news', { drawer: { day: range === 'day' ? '2026-12-26' : '', today: range === 'day', range, items: urls[range].map((u) => clip(u, starred.has(u))) } }));
  } else if (f.type === 'prospects.star') {
    if (f.starred) starred.add(String(f.url)); else starred.delete(String(f.url));
    ws.say(custom('prospects.star', { url: f.url, starred: f.starred }));
  } else surface(ws, f);
};

describe('feedback, stars and older news', () => {
  let saved: MemoryStorage;
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.all = [];
    saved = new MemoryStorage();
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('window', { location: { pathname: '/events' } });
    vi.stubGlobal('localStorage', saved);
    store = { e1: { ...E1 }, e2: { ...E2 } };
    box.answer = surface;
    auth.token = 'token-one';
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetModules();
  });
  const said = { want: 'less' as const, note: 'too far from home' };
  const kept = () => JSON.parse(saved.getItem([...saved.data.keys()].find((k) => k.startsWith('oj-prospects-copy-v1:'))!)!).news;

  it('saves feedback without answering the card, and with an answer in one frame', async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    expect(prospects.answerSuggestion('e1', null, said)).toBe(true);
    let s = prospects.currentProspects();
    expect(s.answering).toBeNull();
    expect(s.pending[0]).toMatchObject({ id: 'e1', feedback: said });
    prospects.answerSuggestion('e1', 'refused', { want: 'less', note: 'again' });
    s = prospects.currentProspects();
    expect(s.pending).toEqual([]);
    expect(s.failed).toBeNull();
    expect(ws.sent.filter((f) => f.type === 'prospects.answer')).toEqual([
      { type: 'prospects.answer', id: 'e1', feedback: said },
      { type: 'prospects.answer', id: 'e1', status: 'refused', feedback: { want: 'less', note: 'again' } },
    ]);
  });

  it("a list read before the feedback is not its reply", async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = null;
    prospects.answerSuggestion('e1', null, said);
    ws.say(custom('prospects.read', read()));
    expect(prospects.currentProspects().answering).toBe('e1');
  });

  it('says so when an older addon refuses feedback, or drops it from an accept', async () => {
    const { prospects } = await boot();
    prospects.loadProspects();
    box.answer = (ws, f) => {
      if (f.type !== 'prospects.answer') return surface(ws, f);
      if (!f.status) return ws.say(custom('prospects.read', { error: 'an answer is an event id and one of (accepted, refused, pending)' }));
      surface(ws, { ...f, feedback: undefined });
    };
    prospects.answerSuggestion('e1', null, said);
    expect(prospects.currentProspects().failed?.message).toMatch(/cannot take feedback yet/);
    prospects.answerSuggestion('e1', 'accepted', said);
    const s = prospects.currentProspects();
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
    expect(s.failed).toMatchObject({ id: 'e1', message: expect.stringMatching(/cannot take feedback yet/) });
  });

  it('shows a week, then what this session read of it at once, and keeps only the latest day for offline', async () => {
    const { prospects, ws } = await boot();
    box.answer = ranged(new Set());
    prospects.loadProspects();
    prospects.showNews('week');
    expect(ws.sent[ws.sent.length - 1]).toEqual({ type: 'prospects.news', range: 'week' });
    expect(prospects.currentProspects().clippings.map((c) => c.url)).toEqual(['b', 'a']);
    expect(kept().clippings.map((c: { url: string }) => c.url)).toEqual(['a']);
    prospects.showNews('day');
    box.answer = null;
    prospects.showNews('week');
    expect(prospects.currentProspects()).toMatchObject({ news: 'loading', newsRange: 'week', clippings: [{ url: 'b' }, { url: 'a' }] });
  });

  it('a reply for the range left meanwhile does not replace the one on screen', async () => {
    const { prospects, ws } = await boot();
    const answer = ranged(new Set());
    box.answer = answer;
    prospects.loadProspects();
    const queue: Frame[] = [];
    box.answer = (_, f) => { queue.push(f); };
    prospects.showNews('week');
    prospects.showNews('month');
    answer(ws, queue[0]);
    expect(prospects.currentProspects()).toMatchObject({ news: 'loading', newsRange: 'month', clippings: [] });
    answer(ws, queue[1]);
    expect(prospects.currentProspects().clippings.map((c) => c.url)).toEqual(['c', 'b', 'a']);
  });

  it('says an older addon has only its latest day, never showing that day as the week', async () => {
    const { prospects } = await boot();
    prospects.loadProspects();
    prospects.showNews('week');
    const s = prospects.currentProspects();
    expect(s.clippings).toEqual([]);
    expect(s.newsNote).toMatch(/only show its latest day/);
    prospects.showNews('day');
    expect(prospects.currentProspects().clippings).toHaveLength(1);
  });

  it('draws a star at once in every range and in the offline copy', async () => {
    const { prospects, ws } = await boot();
    const starred = new Set<string>();
    box.answer = ranged(starred);
    prospects.loadProspects();
    prospects.showNews('week');
    box.answer = null;
    prospects.starNews(prospects.currentProspects().clippings[1]);
    expect(prospects.currentProspects()).toMatchObject({ starring: ['a'], clippings: [{ starred: false }, { starred: true }] });
    expect(prospects.starNews(prospects.currentProspects().clippings[1])).toBe(false);
    ws.say(custom('prospects.star', { url: 'a', starred: true }));
    expect(prospects.currentProspects().starring).toEqual([]);
    expect(kept().clippings[0].starred).toBe(true);
    prospects.showNews('day');
    expect(prospects.currentProspects().clippings[0].starred).toBe(true);
  });

  it('puts a star back when the box never answers, even after a list was read meanwhile, or refuses it', async () => {
    const { prospects, ws } = await boot();
    box.answer = ranged(new Set());
    prospects.loadProspects();
    box.answer = (w, f) => { if (f.type === 'prospects.news') ranged(new Set())(w, f); }; // an older door drops the star
    prospects.starNews(prospects.currentProspects().clippings[0]);
    prospects.loadProspects();
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    let s = prospects.currentProspects();
    expect(s.clippings[0].starred).toBe(false);
    expect(s.starFailed?.url).toBe('a');
    prospects.starNews(s.clippings[0]);
    ws.say(custom('refused', { type: 'prospects.star', error: 'no' }));
    s = prospects.currentProspects();
    expect(s.clippings[0].starred).toBe(false);
    expect(s.starFailed?.message).toMatch(/cannot keep stars yet/);
    expect(s.news).not.toBe('off');
  });
});

class MemoryStorage {
  data = new Map<string, string>();
  get length() { return this.data.size; }
  key(i: number) { return [...this.data.keys()][i] ?? null; }
  getItem(k: string) { return this.data.get(k) ?? null; }
  setItem(k: string, v: string) { this.data.set(k, String(v)); }
  removeItem(k: string) { this.data.delete(k); }
}

describe("the page's copy for offline", () => {
  let saved: MemoryStorage;
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.all = [];
    saved = new MemoryStorage();
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('window', { location: { pathname: '/events' } });
    vi.stubGlobal('localStorage', saved);
    store = { e1: { ...E1 }, e2: { ...E2 } };
    box.answer = surface;
    auth.token = 'token-one';
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  // A later start of the app: a new session on the same door, its modules fresh, the storage kept.
  async function restart() {
    vi.resetModules();
    FakeSocket.all = [];
    return boot();
  }

  it('shows the last lists at once on a later start, keeps them while the box is away, and the box replaces them', async () => {
    let { prospects } = await boot();
    prospects.loadProspects();
    expect([...saved.data.keys()].filter((k) => k.startsWith('oj-prospects-copy-v1:'))).toHaveLength(1);

    box.answer = null; // the box does not answer this time
    let ws: FakeSocket;
    ({ prospects, ws } = await restart());
    prospects.loadProspects();
    let s = prospects.currentProspects();
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    expect(s.accepted.map((e) => e.id)).toEqual(['e2']);
    expect(s.clippings.map((c) => c.title)).toEqual(['A patch for the bug']);
    expect(s.newsDay).toBe('2026-12-26');
    expect(s.keptAt).toEqual(expect.any(Number));
    vi.advanceTimersByTime(prospects.ANSWER_WAIT_MS);
    s = prospects.currentProspects();
    expect(s.events).toBe('unreachable');
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    // Offline: the socket drops, the kept lists stay, and an answer is not sent.
    ws.readyState = 3;
    ws.onclose?.({ code: 1006, reason: '' });
    prospects.loadProspects();
    s = prospects.currentProspects();
    expect(s.events).toBe('unreachable');
    expect(s.clippings.map((c) => c.title)).toEqual(['A patch for the bug']);
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(false);

    ({ prospects } = await restart());
    box.answer = surface;
    store.e1 = { ...E1, status: 'accepted' };
    prospects.loadProspects();
    s = prospects.currentProspects();
    expect(s.events).toBe('ready');
    expect(s.pending).toEqual([]);
    expect(s.accepted.map((e) => e.id)).toEqual(['e1', 'e2']);
    expect(s.keptAt).toBeNull();
  });

  it("never shows another token's copy, and drops it", async () => {
    let { prospects } = await boot();
    prospects.loadProspects();
    auth.token = 'token-two';
    box.answer = null;
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().pending).toEqual([]);
    expect(prospects.currentProspects().keptAt).toBeNull();
    expect([...saved.data.keys()].filter((k) => k.startsWith('oj-prospects-copy-v1:'))).toHaveLength(0);
  });

  it('a box that cannot read its store, or a copy that cannot be read, does not wipe or break the page', async () => {
    let { prospects } = await boot();
    prospects.loadProspects();
    box.answer = (ws, f) => {
      if (f.type === 'prospects.suggestions') ws.say(custom('prospects.read', { error: 'store unreadable' }));
    };
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().eventsNote).toBe('store unreadable');
    box.answer = null;
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().pending.map((e) => e.id)).toEqual(['e1']);

    const key = [...saved.data.keys()].find((k) => k.startsWith('oj-prospects-copy-v1:'))!;
    saved.setItem(key, '{"events": {"at": "x"}}');
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().pending).toEqual([]);
    expect(saved.getItem(key)).toBeNull();
  });

  it("an error alone keeps the lists on screen and the copy; the addon off empties the screen but not the copy", async () => {
    let { prospects, ws } = await boot();
    prospects.loadProspects();
    ws.say(custom('prospects.read', { error: 'store unreadable' }));
    ws.say(custom('prospects.news', { error: 'news unreadable' }));
    let s = prospects.currentProspects();
    expect(s.eventsNote).toBe('store unreadable');
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    expect(s.clippings).toHaveLength(1);

    box.answer = (w, f) => w.say({ type: 'CUSTOM', name: 'refused', value: { type: f.type } });
    ({ prospects, ws } = await restart());
    prospects.loadProspects();
    s = prospects.currentProspects();
    expect(s.events).toBe('off');
    expect(s.pending).toEqual([]);
    expect(s.clippings).toEqual([]);
    expect(s.keptAt).toBeNull();
    box.answer = null;
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().pending.map((e) => e.id)).toEqual(['e1']);
  });

  it("deletes an older version's copy, never seeds an empty one, and refuses one missing a field the page reads", async () => {
    saved.setItem('oj-prospects-copy-v0:abc', '{}');
    saved.setItem('oj-prospects-settings', '{}');
    store = {};
    let { prospects } = await boot();
    prospects.loadProspects();
    expect(saved.getItem('oj-prospects-copy-v0:abc')).toBeNull();
    expect(saved.getItem('oj-prospects-settings')).toBe('{}');
    box.answer = null;
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().clippings).toHaveLength(1);
    expect(prospects.currentProspects().pending).toEqual([]);

    const key = [...saved.data.keys()].find((k) => k.startsWith('oj-prospects-copy-v1:'))!;
    saved.setItem(key, JSON.stringify({ events: { at: 1, pending: [{ id: 'x', date: '2999-01-01' }], accepted: [] } }));
    ({ prospects } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().pending).toEqual([]);
    expect(saved.getItem(key)).toBeNull();
  });

  it('the session ending deletes the copy, and keptAt follows the half still from the copy', async () => {
    let { live, prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = null;
    ({ live, prospects, ws } = await restart());
    prospects.loadProspects();
    expect(prospects.currentProspects().keptAt).toEqual(expect.any(Number));
    ws.say(custom('prospects.read', read()));
    expect(prospects.currentProspects().keptAt).toEqual(expect.any(Number)); // the news is still the copy's
    ws.say(custom('prospects.news', NEWS));
    expect(prospects.currentProspects().keptAt).toBeNull();
    live.stopTalk();
    expect([...saved.data.keys()].filter((k) => k.startsWith('oj-prospects-copy-'))).toEqual([]);
  });

  it('a session ending deletes the copy even when the page was never opened, and a reconnect keeps it', async () => {
    let { prospects, ws } = await boot();
    prospects.loadProspects();
    const key = [...saved.data.keys()].find((k) => k.startsWith('oj-prospects-copy-v1:'))!;
    ws.readyState = 3;
    ws.onclose?.({ code: 1006, reason: '' });
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.all.length).toBeGreaterThan(1); // it reconnected
    expect(saved.getItem(key)).not.toBeNull();

    vi.resetModules();
    FakeSocket.all = [];
    const live = await import('./talkLive');
    live.startTalk();
    FakeSocket.all[0].open();
    live.stopTalk(); // the page was not opened in this session
    expect(saved.getItem(key)).toBeNull();
  });

  it('moving to another door deletes the copy too', async () => {
    const { live, prospects } = await boot();
    prospects.loadProspects();
    expect([...saved.data.keys()].some((k) => k.startsWith('oj-prospects-copy-'))).toBe(true);
    live.startTalk('https://other.example/agent');
    expect([...saved.data.keys()].some((k) => k.startsWith('oj-prospects-copy-'))).toBe(false);
  });

  it("holds an answer on the copy's cards until the box confirms them, even when it replies with an error alone", async () => {
    let { prospects, ws } = await boot();
    prospects.loadProspects();
    box.answer = null;
    ({ prospects, ws } = await restart());
    prospects.loadProspects();
    ws.say(custom('prospects.read', { error: 'store unreadable' }));
    expect(prospects.currentProspects().eventsKept).toBe(true);
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(false);
    expect(ws.sent.filter((f) => f.type === 'prospects.answer')).toEqual([]);
    ws.say(custom('prospects.read', read()));
    expect(prospects.currentProspects().eventsKept).toBe(false);
    expect(prospects.answerSuggestion('e1', 'accepted')).toBe(true);
  });

  it("a handler failing on the box once is an error, not the addon off: the lists stay", async () => {
    const { prospects, ws } = await boot();
    prospects.loadProspects();
    ws.say(custom('error', { type: 'prospects.suggestions', error: 'OSError: disk' }));
    ws.say(custom('error', { type: 'prospects.news', error: 'OSError: disk' }));
    const s = prospects.currentProspects();
    expect(s.events).toBe('ready');
    expect(s.eventsNote).toBe('OSError: disk');
    expect(s.newsNote).toBe('OSError: disk');
    expect(s.pending.map((e) => e.id)).toEqual(['e1']);
    expect(s.clippings).toHaveLength(1);
  });
});
