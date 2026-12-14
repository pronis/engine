// The phone's own copy of the talks: the list, and the threads it has read, kept in localStorage so
// the app shows them at once and offline. The box stays the truth: its list and its thread snapshot
// replace what is shown (talk.ts `saved`), and its list decides which talks the copy still holds.
import { initialTalk, type Frame, type TalkEntry, type TalkMessage, type TalkState } from './talk';

/** Bumped when the stored shape changes: an older copy is dropped, never read. */
export const COPY_VERSION = 1;
/** Talks listed: a phone's list stays a screen or two, and the box holds the rest. */
export const MAX_TALKS = 30;
/** Threads kept whole: each can hold tool results, and localStorage is ~5 MB shared with the app's settings. */
export const MAX_THREADS = 12;
/** Messages per thread: the last ones, which is what a talk is reopened for. */
export const MAX_MESSAGES = 60;

export interface SavedThread {
  at: number;
  messages: TalkMessage[];
}

export interface Copy {
  v: typeof COPY_VERSION;
  at: number;
  current: string | null;
  talks: TalkEntry[];
  threads: Record<string, SavedThread>;
}

type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

/** One copy per box: the door's address and the token, hashed so the token is never in a key. */
export function copyKey(base: string, token: string): string {
  let h = 0x811c9dc5;
  for (const ch of `${base}\n${token}`) h = Math.imul(h ^ ch.charCodeAt(0), 0x01000193) >>> 0;
  return `oj-talk-copy-v${COPY_VERSION}:${h.toString(16)}`;
}

const isObject = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x);
const isMessage = (m: unknown) => isObject(m) && typeof m.role === 'string' && typeof m.content === 'string';
const isTalk = (t: unknown) => isObject(t) && typeof t.id === 'string' && typeof t.title === 'string';

/** The stored text as a Copy, or null when it is not one this version wrote. */
export function parseCopy(raw: string | null): Copy | null {
  if (!raw) return null;
  try {
    const c: unknown = JSON.parse(raw);
    if (!isObject(c) || c.v !== COPY_VERSION || typeof c.at !== 'number' || !Array.isArray(c.talks)
      || !c.talks.every(isTalk) || !isObject(c.threads)) return null;
    for (const t of Object.values(c.threads)) {
      if (!isObject(t) || typeof t.at !== 'number' || !Array.isArray(t.messages) || !t.messages.every(isMessage)) return null;
    }
    return c as unknown as Copy;
  } catch {
    return null;
  }
}

/** A copy that cannot be read is deleted, so it is not tried at every start. */
export function loadCopy(store: Store, key: string): Copy | null {
  try {
    const raw = store.getItem(key);
    const copy = parseCopy(raw);
    if (!copy && raw !== null) store.removeItem(key);
    return copy;
  } catch {
    return null;
  }
}

/** Best effort: a full or blocked storage leaves the phone as it was before it kept a copy. */
export function saveCopy(store: Store, key: string, copy: Copy): void {
  try {
    store.setItem(key, JSON.stringify(copy));
  } catch {
    try { store.removeItem(key); } catch { /* nothing more to do */ }
  }
}

/** The state a start begins from: the saved list, and the thread the phone last had open, as a shown copy. */
export function seedTalk(copy: Copy | null): TalkState {
  if (!copy) return initialTalk;
  const thread = copy.current ? copy.threads[copy.current] : undefined;
  return {
    ...initialTalk, talks: copy.talks, current: copy.current,
    saved: thread && copy.current ? { id: copy.current, at: thread.at, messages: thread.messages } : null,
  };
}

/** A talk opened: its saved thread shows at once while the box answers. Not for a talk the box is
 * answering, which the copy would freeze; the box's reply to the open decides that. */
export function openSaved(s: TalkState, copy: Copy | null, id: string): TalkState {
  const thread = copy?.threads[id];
  if (!thread || s.talks.find((t) => t.id === id)?.answering) return s;
  return { ...s, saved: { id, at: thread.at, messages: thread.messages } };
}

// A copy holds a talk as it was at rest: how far an answer was says nothing once the app is reopened.
const atRest = ({ answering: _a, steps: _s, ...t }: TalkEntry): TalkEntry => t;

/** The newest `MAX_TALKS` talks by the box's `updated`, the live one always, in the box's order. */
function keptTalks(talks: TalkEntry[], current: string | null): TalkEntry[] {
  if (talks.length <= MAX_TALKS) return talks.map(atRest);
  const newest = [...talks].sort((a, b) => (b.updated || '').localeCompare(a.updated || ''));
  const keep = new Set(newest.filter((t) => t.id !== current).slice(0, MAX_TALKS - 1).map((t) => t.id));
  if (current) keep.add(current);
  return talks.filter((t) => keep.has(t.id)).map(atRest);
}

/** The live thread, when it is known to belong to the live talk and is settled: no reply still being
 * written, and not a talk an @jarvis turn is answering (its reply lands in the file later). */
function settledThread(s: TalkState): TalkMessage[] | null {
  if (!s.owner || s.replying || !s.messages.length || s.messages.some((m) => m.open)) return null;
  if (s.talks.find((t) => t.id === s.owner)?.answering) return null;
  return s.messages.slice(-MAX_MESSAGES);
}

/** The copy after a frame, or null when nothing is worth writing: only a talk list and a turn's end
 * are, never a streamed token. `prev` and `next` are the state around the frame. */
export function nextCopy(copy: Copy | null, prev: TalkState, next: TalkState, ev: Frame, now: number): Copy | null {
  const listed = ev?.type === 'CUSTOM' && ev.name === 'talk.list' && !ev.value?.error;
  const ended = prev.replying && !next.replying;
  if (!listed && !ended) return null;
  const messages = settledThread(next);
  if (!listed && !messages) return null;
  const talks = listed ? keptTalks(next.talks, next.current) : copy?.talks ?? keptTalks(next.talks, next.current);
  const ids = new Set(talks.map((t) => t.id));
  const threads: Record<string, SavedThread> = {};
  for (const [id, t] of Object.entries(copy?.threads ?? {})) if (ids.has(id)) threads[id] = t;
  if (messages && next.owner && ids.has(next.owner)) threads[next.owner] = { at: now, messages };
  const newest = Object.entries(threads).sort((a, b) => b[1].at - a[1].at).slice(0, MAX_THREADS);
  return {
    v: COPY_VERSION, at: now, current: listed ? next.current : copy?.current ?? next.current,
    talks, threads: Object.fromEntries(newest),
  };
}
