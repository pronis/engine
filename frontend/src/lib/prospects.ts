// The owner's Events and news page: the prospects addon's suggested events and graded news, read
// and answered over the owner's Talk socket (talkLive.ts). The door relays only the three kinds
// below to the box, which answers them as the `phone` principal; the cockpit token never leaves it.
// Reached only from ProspectsPage, which is mounted for the box's owner alone.
import { useSyncExternalStore } from 'react';
import type { Frame } from './talk';
import { currentTalk, sendTalk, takeFrames } from './talkLive';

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
}

export interface Clipping {
  url: string;
  title: string;
  feed: string;
  published: string;
  score: number;
  why: string;
}

/** `off`: the box has no handler for these kinds (the addon is off or older than this page). */
export type Phase = 'loading' | 'ready' | 'off' | 'unreachable';

export interface Prospects {
  events: Phase;
  pending: Suggestion[];
  accepted: Suggestion[];
  /** What the box said when it could not read its suggestions (an unreadable store). */
  eventsNote: string;
  news: Phase;
  clippings: Clipping[];
  newsDay: string;
  newsToday: boolean;
  newsNote: string;
  /** The suggestion whose answer is on its way; replies carry no id, so one at a time. */
  answering: string | null;
  failed: { id: string; message: string } | null;
  /** Why the box is unreachable, shown above both sections. */
  note: string;
}

/** How long a read or an answer waits before the page says the box did not answer. */
export const ANSWER_WAIT_MS = 15_000;
const NO_ANSWER = 'The box did not answer. Its door may be on an older release that does not pass this page through yet; it updates itself on its next daily sync.';

const initial: Prospects = {
  events: 'loading', pending: [], accepted: [], eventsNote: '',
  news: 'loading', clippings: [], newsDay: '', newsToday: false, newsNote: '',
  answering: null, failed: null, note: '',
};
let state = initial;
const listeners = new Set<() => void>();
const timers: Partial<Record<'events' | 'news' | 'answer', ReturnType<typeof setTimeout>>> = {};
/** The answer on its way: replies carry no id, so its reply is the one whose lists show the new status. */
let asked: { id: string; status: 'accepted' | 'refused' | 'pending'; was: string } | null = null;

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
    if (state.answering && asked) {
      const pending = list<Suggestion>(value.pending);
      const accepted = list<Suggestion>(value.accepted);
      // A refused answer (the id is gone, a bad status) comes back as an error alone: the list stays.
      if (value.error && !Array.isArray(value.pending)) {
        clearTimeout(timers.answer);
        set({ answering: null, failed: { id: asked.id, message: String(value.error) } });
        return true;
      }
      const now = pending.some((e) => e.id === asked!.id) ? 'pending' : accepted.some((e) => e.id === asked!.id) ? 'accepted' : 'refused';
      // A list read before the answer (even one that outlived its wait) shows the old status: not the answer's reply.
      // Undoing an accept the calendar already holds: the card comes back pending, and the calendar filter hides it.
      const hidden = asked.status === 'pending' && asked.was === 'accepted' && now === 'refused';
      // A box that could not read its store says nothing about the answer: wait for the real reply or the timeout.
      if ((now !== asked.status && !hidden) || value.error) {
        clearTimeout(timers.events);
        if (state.events === 'loading') set({ events: 'ready', pending, accepted, eventsNote: String(value.error ?? ''), note: '' });
        return true;
      }
      clearTimeout(timers.answer);
    }
    set({
      events: 'ready', pending: list(value.pending), accepted: list(value.accepted), eventsNote: String(value.error ?? ''),
      answering: null, note: '', failed: null,
    });
    clearTimeout(timers.events);
    return true;
  }
  if (frame.name === 'prospects.news') {
    clearTimeout(timers.news);
    const drawer = value.drawer ?? {};
    set({
      news: 'ready', clippings: list(drawer.items), newsDay: String(drawer.day ?? ''), newsToday: !!drawer.today,
      newsNote: String(value.error ?? ''), note: '',
    });
    return true;
  }
  if (frame.name !== 'refused' && frame.name !== 'error') return false;
  const kind = String(value.type ?? '');
  if (!kind.startsWith('prospects.')) return false;
  if (kind === 'prospects.suggestions') {
    clearTimeout(timers.events);
    set({ events: 'off' });
  } else if (kind === 'prospects.news') {
    clearTimeout(timers.news);
    set({ news: 'off' });
  } else if (kind === 'prospects.answer' && state.answering) {
    clearTimeout(timers.answer);
    set({ answering: null, failed: { id: state.answering, message: String(value.error ?? 'The box refused the answer.') } });
  }
  return true;
}

let release: (() => void) | null = null;

/** Ask the box for both lists again; with the socket down, say so at once. */
export function loadProspects(): void {
  release ??= takeFrames(take, resetProspects);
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
  if (!state.answering && !ask('events', 'prospects.suggestions')) return away('The box is not connected.');
  ask('news', 'prospects.news');
}

// Loading first: the reply can arrive before sendTalk returns.
function ask(key: 'events' | 'news', type: string): boolean {
  set({ [key]: 'loading' });
  wait(key, () => set({ [key]: 'unreachable', note: NO_ANSWER }));
  if (sendTalk({ type })) return true;
  clearTimeout(timers[key]);
  return false;
}

/** Accept, refuse or take back one suggestion, as the cockpit's buttons do; false when nothing was sent. */
export function answerSuggestion(id: string, status: 'accepted' | 'refused' | 'pending'): boolean {
  if (state.answering || state.events === 'loading') return false;
  asked = { id, status, was: state.accepted.some((e) => e.id === id) ? 'accepted' : state.pending.some((e) => e.id === id) ? 'pending' : 'refused' };
  set({ answering: id, failed: null });
  wait('answer', () => set({ answering: null, failed: { id, message: 'The box did not answer, so this may not be saved. Refresh to see.' } }));
  if (sendTalk({ type: 'prospects.answer', id, status })) return true;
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
  asked = null;
  set(initial);
}

export function useProspects(): Prospects {
  return useSyncExternalStore(subscribe, currentProspects);
}
