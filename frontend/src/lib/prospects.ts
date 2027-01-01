// The owner's Events and news page: the prospects addon's suggested events and graded news, read
// and answered over the owner's Talk socket (talkLive.ts). The door relays only the kinds
// below to the box, which answers them as the `phone` principal; the cockpit token never leaves it.
// Reached only from ProspectsPage, which is mounted for the box's owner alone.
import { useSyncExternalStore } from 'react';
import type { Frame } from './talk';
import { dropOtherCopies, PAGE_COPY_FAMILY } from './talkCopy';
import { copyKeyFor, currentTalk, sendTalk, takeFrames } from './talkLive';

/** What the owner said about a suggestion; the events job reads it on its next run. */
export interface Feedback {
  want: 'more' | 'less' | '';
  note: string;
}
/** The box refuses a longer note (prospects/store.py MAX_NOTE). */
export const NOTE_MAX = 300;

export interface Suggestion {
  id: string;
  title: string;
  url?: string;
  date: string;
  start?: string | null;
  end?: string | null;
  where?: string;
  cost?: string;
  category?: string;
  score?: number;
  why?: string;
  deadline?: string;
  clash?: string;
  feedback?: Feedback;
}

export interface Clipping {
  url: string;
  title: string;
  feed: string;
  published: string;
  score: number;
  why: string;
  /** Absent from a box whose addon has no stars yet: no star is drawn then. */
  starred?: boolean;
}

/** The news to show, each ranked by score: the latest day, the last 7 or 30 days, or what was starred. */
export type NewsRange = 'day' | 'week' | 'month' | 'starred';

/** `off`: the box has no handler for these kinds (the addon is off or older than this page). */
export type Phase = 'loading' | 'ready' | 'off' | 'unreachable';

export interface Prospects {
  events: Phase;
  pending: Suggestion[];
  accepted: Suggestion[];
  /** What the box said when it could not read its suggestions (an unreadable store). */
  eventsNote: string;
  news: Phase;
  newsRange: NewsRange;
  clippings: Clipping[];
  newsDay: string;
  newsToday: boolean;
  newsNote: string;
  /** Items whose star is on its way to the box: shown as pressed already, put back if it fails. */
  starring: string[];
  starFailed: { url: string; message: string } | null;
  /** The suggestion whose answer is on its way; replies carry no id, so one at a time. */
  answering: string | null;
  failed: { id: string; message: string } | null;
  /** Why the box is unreachable, shown above both sections. */
  note: string;
  /** When the phone kept the lists shown, while one still comes from its copy rather than the box. */
  keptAt: number | null;
  /** The cards are the phone's copy, not yet confirmed by the box: they may be days old, so not answered. */
  eventsKept: boolean;
}

/** How long a read or an answer waits before the page says the box did not answer. */
export const ANSWER_WAIT_MS = 15_000;
const NO_ANSWER = 'The box did not answer. Its door may be on an older release that does not pass this page through yet; it updates itself on its next daily sync.';

const OLD_NEWS = 'This box can only show its latest day for now. It updates itself on its next daily sync.';
const OLD_FEEDBACK = 'This box cannot take feedback yet. It updates itself on its next daily sync.';

const initial: Prospects = {
  events: 'loading', pending: [], accepted: [], eventsNote: '',
  news: 'loading', newsRange: 'day', clippings: [], newsDay: '', newsToday: false, newsNote: '', starring: [], starFailed: null,
  answering: null, failed: null, note: '', keptAt: null, eventsKept: false,
};

// The phone's copy of the last lists read, one per box (talkCopy.ts keys it as Talk's own copy), so the
// page shows them at once and offline. The box stays the truth: each list it sends replaces the copy's.
/** Bumped when the stored shape changes: an older copy is dropped, never read. */
export const KEPT_PREFIX = `${PAGE_COPY_FAMILY}v1:`;
interface Kept {
  events?: { at: number; pending: Suggestion[]; accepted: Suggestion[] };
  news?: { at: number; clippings: Clipping[]; day: string };
}
const storage = (): Storage | null => (typeof localStorage === 'undefined' ? null : localStorage);
/** The copy this session reads and writes; null until a session's first load. */
let keptKey: string | null = null;
/** The lists on screen that came from the copy, not yet replaced by the box's. */
const fromCopy: Record<'events' | 'news', number | null> = { events: null, news: null };
/** The older kept time of the halves still shown from the copy, or null when the box replaced both. */
const keptTime = (): number | null => {
  const at = [fromCopy.events, fromCopy.news].filter((t): t is number => t !== null);
  return at.length ? Math.min(...at) : null;
};
/** The news read this session, by range: switching shows it at once while the box is asked again. */
type NewsList = Pick<Prospects, 'clippings' | 'newsDay' | 'newsToday'>;
let lists: Partial<Record<NewsRange, NewsList>> = {};
const isObj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x);
const items = (x: unknown, fields: string[]): boolean => Array.isArray(x) && x.every((i) => isObj(i) && fields.every((f) => typeof i[f] === 'string'));

/** The fields the page reads as text: a copy missing one would break the render, so it is not read. */
const EVENT_FIELDS = ['id', 'title', 'date'];
const CLIP_FIELDS = ['url', 'title'];

/** The stored copy, or null; one this version cannot read is deleted. */
function readKept(store: Storage, key: string): Kept | null {
  try {
    const raw = store.getItem(key);
    if (raw === null) return null;
    const k: unknown = JSON.parse(raw);
    const ev = isObj(k) ? k.events : undefined;
    const nw = isObj(k) ? k.news : undefined;
    const okEv = ev === undefined || (isObj(ev) && typeof ev.at === 'number' && items(ev.pending, EVENT_FIELDS) && items(ev.accepted, EVENT_FIELDS));
    const okNw = nw === undefined || (isObj(nw) && typeof nw.at === 'number' && items(nw.clippings, CLIP_FIELDS) && typeof nw.day === 'string');
    if (isObj(k) && okEv && okNw) return k as Kept;
    store.removeItem(key);
  } catch { /* unreadable: shown as nothing kept */ }
  return null;
}

/** Best effort, like Talk's copy: a full or blocked storage leaves the page as it was without one. */
function keep(part: Kept): void {
  const store = storage();
  if (!store || !keptKey) return;
  try {
    store.setItem(keptKey, JSON.stringify({ ...readKept(store, keptKey), ...part }));
  } catch {
    try { store.removeItem(keptKey); } catch { /* nothing more to do */ }
  }
}

const localDay = (d = new Date()): string =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

/** At a session's first load: the lists this phone kept for its box, until the box sends its own. */
function seed(): void {
  const store = storage();
  const key = copyKeyFor(KEPT_PREFIX);
  if (!store || !key || key === keptKey) return;
  keptKey = key;
  dropOtherCopies(store, key, PAGE_COPY_FAMILY);
  const k = readKept(store, key);
  const next: Partial<Prospects> = {};
  const ev = k?.events;
  if (ev && (ev.pending.length || ev.accepted.length) && !state.pending.length && !state.accepted.length) {
    Object.assign(next, { pending: ev.pending, accepted: ev.accepted });
    fromCopy.events = ev.at;
  }
  const nw = k?.news;
  if (nw?.clippings.length && !state.clippings.length) {
    lists.day = { clippings: nw.clippings, newsDay: nw.day, newsToday: nw.day === localDay() };
    if (state.newsRange === 'day') Object.assign(next, lists.day);
    fromCopy.news = nw.at;
  }
  if (keptTime() !== null) set({ ...next, keptAt: keptTime(), eventsKept: fromCopy.events !== null });
}

/** The box sent this list: it replaces the copy's on screen, and in storage unless the box could not
 * read its own store or has the addon off (`failed`): that must not wipe what the phone kept. */
function fresh(part: 'events' | 'news', failed: boolean): void {
  fromCopy[part] = null;
  if (!failed && part === 'events') keep({ events: { at: Date.now(), pending: state.pending, accepted: state.accepted } });
  if (!failed && part === 'news') keep({ news: { at: Date.now(), clippings: state.clippings, day: state.newsDay } });
  if (state.keptAt !== keptTime() || state.eventsKept !== (fromCopy.events !== null)) set({ keptAt: keptTime(), eventsKept: fromCopy.events !== null });
}
let state = initial;
const listeners = new Set<() => void>();
const timers: Partial<Record<'events' | 'news' | 'answer', ReturnType<typeof setTimeout>>> = {};
/** The answer on its way: replies carry no id, so its reply is the one whose lists show the new status. */
let asked: { id: string; status: Status | null; was: string; feedback?: Feedback } | null = null;
type Status = 'accepted' | 'refused' | 'pending';
/** Stars on their way, each with what it was before and the wait for its answer. */
const stars = new Map<string, { was: boolean; timer: ReturnType<typeof setTimeout> }>();

function set(next: Partial<Prospects>): void {
  state = { ...state, ...next };
  for (const l of listeners) l();
}

function wait(key: 'events' | 'news' | 'answer', gaveUp: () => void): void {
  clearTimeout(timers[key]);
  timers[key] = setTimeout(gaveUp, ANSWER_WAIT_MS);
}

const list = <T,>(v: unknown): T[] => (Array.isArray(v) ? v : []);

/** The page's reading of one frame from the box; false for a frame that is not this page's. */
function take(frame: Frame): boolean {
  if (frame?.type !== 'CUSTOM') return false;
  const value = frame.value ?? {};
  if (frame.name === 'prospects.read') {
    let lost: Prospects['failed'] = null;
    if (state.answering && asked) {
      const pending = list<Suggestion>(value.pending);
      const accepted = list<Suggestion>(value.accepted);
      // A refused answer (the id is gone, a bad status) comes back as an error alone: the list stays.
      if (value.error && !Array.isArray(value.pending)) {
        clearTimeout(timers.answer);
        // An older addon wants a status with every answer.
        const old = asked.status === null && String(value.error).startsWith('an answer is an event id and one of');
        set({ answering: null, failed: { id: asked.id, message: old ? OLD_FEEDBACK : String(value.error) } });
        return true;
      }
      const now = pending.some((e) => e.id === asked!.id) ? 'pending' : accepted.some((e) => e.id === asked!.id) ? 'accepted' : 'refused';
      // A list read before the answer (even one that outlived its wait) shows the old status: not the answer's reply.
      // Undoing an accept the calendar already holds: the card comes back pending, and the calendar filter hides it.
      const hidden = asked.status === 'pending' && asked.was === 'accepted' && now === 'refused';
      // Feedback alone: the reply is the list whose card carries it, or has no such card any more.
      const card = [...pending, ...accepted].find((e) => e.id === asked!.id);
      const done = asked.status === null ? !card || sameFeedback(card.feedback, asked.feedback) : now === asked.status || hidden;
      // A box that could not read its store says nothing about the answer: wait for the real reply or the timeout.
      if (!done || value.error) {
        clearTimeout(timers.events);
        if (state.events === 'loading') {
          set({ events: 'ready', pending, accepted, eventsNote: String(value.error ?? ''), note: '' });
          fresh('events', !!value.error);
        }
        return true;
      }
      clearTimeout(timers.answer);
      // An older addon takes the answer and drops what came with it.
      if (card && asked.feedback && !sameFeedback(card.feedback, asked.feedback)) lost = { id: card.id, message: OLD_FEEDBACK };
    }
    // A box that could not read its store sends the error alone: what is on screen stays.
    const sent = !value.error || Array.isArray(value.pending);
    const lists = sent ? { pending: list<Suggestion>(value.pending), accepted: list<Suggestion>(value.accepted) } : {};
    set({ events: 'ready', ...lists, eventsNote: String(value.error ?? ''), answering: null, note: '', failed: lost });
    clearTimeout(timers.events);
    if (sent) fresh('events', !!value.error);
    return true;
  }
  if (frame.name === 'prospects.news') {
    const drawer = value.drawer ?? {};
    const sent = !value.error || Array.isArray(drawer.items);
    const read: NewsList = { clippings: list<Clipping>(drawer.items), newsDay: String(drawer.day ?? ''), newsToday: !!drawer.today };
    // An older addon answers every range with its latest day, and does not name it.
    const range = (drawer.range ?? 'day') as NewsRange;
    if (sent) lists[range] = read;
    if (sent && range !== state.newsRange) {
      if (drawer.range) return true; // the range left meanwhile; the one on screen is still to come
      clearTimeout(timers.news);
      set({ news: 'ready', clippings: [], newsNote: OLD_NEWS, note: '' });
      return true;
    }
    clearTimeout(timers.news);
    set({ news: 'ready', ...(sent ? read : {}), newsNote: String(value.error ?? ''), note: '' });
    // Only the latest day is kept for offline; another range leaves the copy as it was.
    if (sent) fresh('news', !!value.error || range !== 'day');
    return true;
  }
  if (frame.name === 'prospects.star') {
    const url = String(value.url ?? '');
    if (value.error) starGone(url ? [url] : state.starring, String(value.error));
    else if (state.starring.includes(url)) {
      settle(url);
      mark(url, !!value.starred);
    }
    return true;
  }
  if (frame.name !== 'refused' && frame.name !== 'error') return false;
  const kind = String(value.type ?? '');
  if (!kind.startsWith('prospects.')) return false;
  if (frame.name === 'error' && (kind === 'prospects.suggestions' || kind === 'prospects.news')) {
    // The box's handler failed this once: say so and keep what is shown; Refresh asks again.
    const key = kind === 'prospects.news' ? 'news' : 'events';
    clearTimeout(timers[key]);
    set(key === 'news' ? { news: 'ready', newsNote: String(value.error ?? '') } : { events: 'ready', eventsNote: String(value.error ?? '') });
  } else if (kind === 'prospects.suggestions') {
    clearTimeout(timers.events);
    set({ events: 'off', pending: [], accepted: [] });
    fresh('events', true);
  } else if (kind === 'prospects.news') {
    clearTimeout(timers.news);
    set({ news: 'off', clippings: [] });
    fresh('news', true);
  } else if (kind === 'prospects.star') {
    starGone(state.starring, 'This box cannot keep stars yet. It updates itself on its next daily sync.');
  } else if (kind === 'prospects.answer' && state.answering) {
    clearTimeout(timers.answer);
    set({ answering: null, failed: { id: state.answering, message: String(value.error ?? 'The box refused the answer.') } });
  }
  return true;
}

const sameFeedback = (a?: Feedback, b?: Feedback): boolean => (a?.want ?? '') === (b?.want ?? '') && (a?.note ?? '') === (b?.note ?? '');

/** Draw `url` starred or not in every list that holds it, the phone's copy of the latest day included. */
function mark(url: string, starred: boolean): void {
  const drawn = (cs: Clipping[]) => cs.map((c) => (c.url === url ? { ...c, starred } : c));
  for (const l of Object.values(lists)) l.clippings = drawn(l.clippings);
  set({ clippings: drawn(state.clippings) });
  const store = storage();
  const kept = store && keptKey ? readKept(store, keptKey)?.news : undefined;
  if (kept) keep({ news: { ...kept, clippings: drawn(kept.clippings) } });
}

/** This star's answer came, or never will. */
function settle(url: string): void {
  clearTimeout(stars.get(url)?.timer);
  stars.delete(url);
  set({ starring: state.starring.filter((u) => u !== url) });
}

/** The box did not take these stars: each goes back to what it was. */
function starGone(urls: string[], message: string): void {
  for (const url of urls) {
    const star = stars.get(url);
    if (!star) continue;
    settle(url);
    mark(url, star.was);
    set({ starFailed: { url, message } });
  }
}

/** Star a news item, or take its star back; drawn at once. False when nothing was sent. */
export function starNews(c: Clipping): boolean {
  if (state.starring.includes(c.url) || c.starred === undefined) return false;
  set({ starring: [...state.starring, c.url], starFailed: null });
  mark(c.url, !c.starred);
  stars.set(c.url, { was: c.starred, timer: setTimeout(() => starGone([c.url], 'The box did not answer, so this may not be saved. Refresh to see.'), ANSWER_WAIT_MS) });
  if (sendTalk({ type: 'prospects.star', url: c.url, starred: !c.starred })) return true;
  starGone([c.url], 'The box is not connected, so nothing was saved.');
  return false;
}

/** Show another range of the news: what this session read of it at once, then the box's. */
export function showNews(range: NewsRange): void {
  if (range === state.newsRange) return;
  set({ newsRange: range, clippings: [], newsDay: '', newsToday: false, ...lists[range], newsNote: '', starFailed: null });
  if (!askNews()) set({ news: 'unreachable', note: state.note || 'The box is not connected.' });
}

const askNews = (): boolean => ask('news', { type: 'prospects.news', ...(state.newsRange === 'day' ? {} : { range: state.newsRange }) });

let release: (() => void) | null = null;

/** Ask the box for both lists again; with the socket down, say so at once. */
export function loadProspects(): void {
  release ??= takeFrames(take, resetProspects);
  seed();
  const { status, reason } = currentTalk();
  const away = (note: string) => {
    // The socket is gone: nothing sent on it will be answered.
    clearTimeout(timers.events);
    clearTimeout(timers.news);
    set({ events: 'unreachable', news: 'unreachable', note });
  };
  // The page asks again once the socket is live (ProspectsPage follows the status).
  if (status === 'connecting') return set({ events: 'loading', news: 'loading' });
  if (status !== 'live') return away(reason || 'The box is not connected.');
  // A list read while an answer is out would be taken for the answer's reply.
  if (!state.answering && !ask('events', { type: 'prospects.suggestions' })) return away('The box is not connected.');
  askNews();
}

// Loading first: the reply can arrive before sendTalk returns.
function ask(key: 'events' | 'news', frame: { type: string; range?: NewsRange }): boolean {
  set({ [key]: 'loading' });
  wait(key, () => set({ [key]: 'unreachable', note: NO_ANSWER }));
  if (sendTalk(frame)) return true;
  clearTimeout(timers[key]);
  return false;
}

/** Accept, refuse or take back one suggestion, as the cockpit's buttons do, with what the owner said about it
 * when given; a null status sends the feedback alone. False when nothing was sent. */
export function answerSuggestion(id: string, status: Status | null, feedback?: Feedback): boolean {
  if (state.answering || state.events === 'loading' || state.eventsKept) return false;
  asked = { id, status, feedback, was: state.accepted.some((e) => e.id === id) ? 'accepted' : state.pending.some((e) => e.id === id) ? 'pending' : 'refused' };
  set({ answering: id, failed: null });
  wait('answer', () => set({ answering: null, failed: { id, message: 'The box did not answer, so this may not be saved. Refresh to see.' } }));
  if (sendTalk({ type: 'prospects.answer', id, ...(status && { status }), ...(feedback && { feedback }) })) return true;
  clearTimeout(timers.answer);
  set({ answering: null, failed: { id, message: 'The box is not connected, so nothing was saved.' } });
  return false;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const currentProspects = (): Prospects => state;

/** Forget the last box's lists: the Talk session ended or moved to another door. */
export function resetProspects(): void {
  for (const t of Object.values(timers)) clearTimeout(t);
  for (const s of stars.values()) clearTimeout(s.timer);
  stars.clear();
  asked = null;
  lists = {};
  // talkLive's session end deletes the stored copy itself, even when this page was never opened.
  keptKey = null;
  fromCopy.events = fromCopy.news = null;
  set(initial);
}

export function useProspects(): Prospects {
  return useSyncExternalStore(subscribe, currentProspects);
}
