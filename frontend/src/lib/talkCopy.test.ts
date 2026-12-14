import { describe, expect, it } from 'vitest';
import { initialTalk, reduce, shownMessages, submitFrame, type Frame, type TalkState } from './talk';
import {
  COPY_PREFIX, COPY_VERSION, MAX_COPY_BYTES, MAX_MESSAGE_CHARS, MAX_MESSAGES, dropOtherCopies, MAX_THREADS, MAX_TALKS, copyKey, loadCopy, nextCopy, openSaved, parseCopy, saveCopy, seedTalk,
  type Copy,
} from './talkCopy';

// Frame shapes as talk.test.ts has them (surface state.py / translate.py / gateway.py).
const T = 'session-abc';
let seq = 0;
const f = (type: string, rest: Frame = {}): Frame => ({ type, threadId: T, timestamp: 1, seq: ++seq, ...rest });
const custom = (name: string, value: Frame) => f('CUSTOM', { name, value });
const row = (id: string, rest: Frame = {}) => ({ id, title: id, updated: `2026-12-${String(10 + (id.length % 9)).padStart(2, '0')}`, count: 2, ...rest });
const list = (talks: Frame[], current = 't1', rest: Frame = {}) => custom('talk.list', { current, talks, ...rest });
const thread = (...texts: string[]) => f('MESSAGES_SNAPSHOT', {
  messages: texts.map((content, i) => ({ id: `m${i}`, role: i % 2 ? 'assistant' : 'user', content })),
});

/** Feed frames through the reducer and the copy, as talkLive does. */
function session(frames: Frame[], from: TalkState = initialTalk, copy: Copy | null = null, at = 1000) {
  let s = from;
  let c = copy;
  let writes = 0;
  for (const ev of frames) {
    const prev = s;
    s = reduce(s, ev);
    const n = nextCopy(c, prev, s, ev, at);
    if (n) { c = n; writes++; }
  }
  return { s, c, writes };
}

const stored = (c: Copy) => JSON.parse(JSON.stringify(c)) as Copy;
const box = (store: Record<string, string> = {}) => ({
  get length() { return Object.keys(store).length; },
  key: (i: number) => Object.keys(store)[i] ?? null,
  getItem: (k: string) => (k in store ? store[k] : null),
  setItem: (k: string, v: string) => { store[k] = v; },
  removeItem: (k: string) => { delete store[k]; },
  store,
});

describe('the phone keeps a copy of the talks', () => {
  const day = [list([row('t1'), row('t2')]), thread('hello', 'hi there')];
  // the box sends the thread, then the list (surface switch_talk)
  const settled = [thread('hello', 'hi there'), list([row('t1'), row('t2')])];

  it('shows the saved copy at once on open: the list, and the current talk\'s thread', () => {
    const { c } = session(settled);
    expect(c).not.toBeNull();
    const s = seedTalk(stored(c!));
    expect(s.talks.map((t) => t.id)).toEqual(['t1', 't2']);
    expect(s.current).toBe('t1');
    expect(shownMessages(s).map((m) => m.content)).toEqual(['hello', 'hi there']);
    expect(s.saved).toMatchObject({ id: 't1', at: 1000 });
  });

  it('shows a saved talk at once on a switch, and the box\'s answer replaces it', () => {
    const { c } = session([...settled, thread('other one'), list([row('t1'), row('t2')], 't2')]);
    const open = openSaved(session(settled).s, stored(c!), 't2');
    expect(shownMessages(open).map((m) => m.content)).toEqual(['other one']);
    expect(open.saved?.id).toBe('t2');
    const answered = reduce(reduce(open, thread('other one', 'edited on the box')), list([row('t1'), row('t2')], 't2'));
    expect(answered.saved).toBeNull();
    expect(shownMessages(answered).map((m) => m.content)).toEqual(['other one', 'edited on the box']);
  });

  it('sends nothing into a copy it is showing', () => {
    const { c } = session(settled);
    expect(submitFrame(seedTalk(stored(c!)), 'hello', true)).toBeNull();
  });

  it('opens nothing from the copy for a talk it never saved', () => {
    const { s, c } = session(settled);
    expect(openSaved(s, c, 't2')).toBe(s);
  });

  it('drops a talk the box deleted and renames one it renamed, at the next list', () => {
    const { c } = session([...settled, thread('other one'), list([row('t1'), row('t2')], 't2')]);
    const seeded = seedTalk(stored(c!));
    const after = session([list([row('t1', { title: 'Renamed' })], 't1')], seeded, stored(c!));
    expect(after.s.talks.map((t) => t.title)).toEqual(['Renamed']);
    expect(Object.keys(after.c!.threads)).toEqual(['t1']);
    // the deleted talk's saved copy, being shown, goes with it
    const shownOpen = openSaved(seeded, stored(c!), 't2');
    expect(reduce(shownOpen, list([row('t1')], 't1')).saved).toBeNull();
  });

  it('never freezes a talk being answered on its saved copy', () => {
    const answering = [row('t1'), row('A', { answering: true, steps: 2 })];
    const { c } = session([...settled, list(answering)]);
    expect(c!.threads.A).toBeUndefined();
    expect(c!.talks.find((t) => t.id === 'A')).not.toHaveProperty('answering');
    expect(c!.talks.find((t) => t.id === 'A')).not.toHaveProperty('steps');
    // a copy saved while it was not answering is not shown once the list says it is
    const withA = session([thread('old a'), list([row('t1'), row('A')], 'A'), thread('x'), list([row('t1'), row('A')], 't1')]);
    const s = openSaved(session(settled).s, withA.c, 'A');
    expect(s.saved?.id).toBe('A');
    const live = reduce(s, list(answering, 't1', { view: { id: 'A', messages: [{ id: 'x', role: 'user', content: 'asked in the room' }] } }));
    expect(live.saved).toBeNull();
    expect(shownMessages(live).map((m) => m.content)).toEqual(['asked in the room']);
    // and the app never opens the copy of a talk its own list says is answering
    const listed = reduce(session(settled).s, list(answering));
    expect(openSaved(listed, withA.c, 'A')).toBe(listed);
  });

  it('writes nothing for each streamed token, only when the turn ends', () => {
    const { s: base, c } = session(settled);
    const turn = [
      f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: true }] }),
      f('TEXT_MESSAGE_START', { messageId: 'a9', role: 'assistant' }),
      ...Array.from({ length: 50 }, (_, i) => f('TEXT_MESSAGE_CONTENT', { messageId: 'a9', delta: `w${i} ` })),
      f('TEXT_MESSAGE_END', { messageId: 'a9' }),
    ];
    const midway = session(turn, base, c);
    expect(midway.writes).toBe(0);
    const ended = session([f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: false }] })], midway.s, c);
    expect(ended.writes).toBe(1);
    expect(ended.c!.threads.t1.messages[ended.c!.threads.t1.messages.length - 1]?.content).toMatch(/^w0 w1 /);
  });

  it('does not file a thread under a talk it does not belong to', () => {
    // the box sent another talk's thread (a switch from the cockpit) and the phone's list still says t1
    const { s, c } = session([...settled, thread('t2 text')]);
    const turn = (on: boolean) => f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: on }] });
    const after = session([turn(true), turn(false)], s, c);
    expect(after.writes).toBe(0);
    expect(c!.threads.t1.messages.map((m) => m.content)).toEqual(['hello', 'hi there']);
  });

  it('says a shown copy is a copy: it has the time it was saved', () => {
    const { c } = session(settled, initialTalk, null, 1234);
    expect(seedTalk(stored(c!)).saved?.at).toBe(1234);
  });

  it('stays bounded: talks, threads and messages per talk, oldest dropped first', () => {
    const many = Array.from({ length: MAX_TALKS + 10 }, (_, i) => ({
      id: `n${i}`, title: `n${i}`, updated: `2026-11-${String(i + 1).padStart(2, '0')}T00`, count: 1,
    }));
    const long = thread(...Array.from({ length: MAX_MESSAGES + 20 }, (_, i) => `line ${i}`));
    const { c } = session([long, list(many, 'n39')]);
    expect(c!.talks).toHaveLength(MAX_TALKS);
    expect(c!.talks.map((t) => t.id)).toContain('n39');
    expect(c!.talks.map((t) => t.id)).not.toContain('n0');
    const msgs = c!.threads.n39.messages;
    expect(msgs).toHaveLength(MAX_MESSAGES);
    expect(msgs[msgs.length - 1]?.content).toBe(`line ${MAX_MESSAGES + 19}`);
    // many threads: the least recently saved go
    let s = session([long, list(many, 'n39')]);
    for (let i = 0; i < MAX_THREADS + 3; i++) {
      s = session([thread(`t ${i}`), list(many, `n${10 + i}`)], s.s, s.c, 2000 + i);
    }
    expect(Object.keys(s.c!.threads)).toHaveLength(MAX_THREADS);
  });
});

describe('a bad saved copy', () => {
  const good = (): Copy => ({
    v: COPY_VERSION, at: 5, current: 't1', talks: [{ id: 't1', title: 'T', updated: '', count: 1 }],
    threads: { t1: { at: 5, messages: [{ id: 'm', role: 'user', content: 'hi' }] } },
  });

  it('is read when well formed', () => {
    expect(parseCopy(JSON.stringify(good()))).toEqual(good());
  });

  it.each([
    ['not JSON', '{nope'],
    ['an old version', JSON.stringify({ ...good(), v: 0 })],
    ['a talk without an id', JSON.stringify({ ...good(), talks: [{ title: 'x' }] })],
    ['a thread that is not a list', JSON.stringify({ ...good(), threads: { t1: { at: 1, messages: 'x' } } })],
    ['an array', '[]'],
    ['null', 'null'],
  ])('is dropped, never shown: %s', (_n, raw) => {
    expect(parseCopy(raw)).toBeNull();
    const b = box({ k: raw });
    expect(loadCopy(b, 'k')).toBeNull();
    expect(b.store.k).toBeUndefined();
    expect(seedTalk(loadCopy(b, 'k'))).toEqual(initialTalk);
  });

  it('survives storage that throws', () => {
    const broken = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('full'); }, removeItem: () => {} };
    expect(loadCopy(broken, 'k')).toBeNull();
    expect(() => saveCopy(broken, 'k', good())).not.toThrow();
  });
});

describe('one copy per box', () => {
  it('keys differ by door address and by token, and never carry the token', () => {
    const a = copyKey('https://one.example:1/agent', 'secret-a');
    expect(a).not.toBe(copyKey('https://two.example:1/agent', 'secret-a'));
    expect(a).not.toBe(copyKey('https://one.example:1/agent', 'secret-b'));
    expect(a).toBe(copyKey('https://one.example:1/agent', 'secret-a'));
    expect(a).not.toContain('secret-a');
  });

  it('a second box reads nothing of the first', () => {
    const b = box();
    const first = session([thread('hello', 'hi'), list([row('t1')])]).c!;
    saveCopy(b, copyKey('https://one.example/agent', 'a'), first);
    expect(loadCopy(b, copyKey('https://one.example/agent', 'a'))).not.toBeNull();
    expect(loadCopy(b, copyKey('https://one.example/agent', 'b'))).toBeNull();
  });
});

// Surface sends the talk.list reply straight to the socket but the snapshot through a queue
// (gateway.py `private_async` / `emit`), so a reply can pass the snapshot it belongs with.
describe('the copy files a thread only under the talk it belongs to', () => {
  const rows = [row('A'), row('B'), row('C')];
  const texts = (c: Copy) => Object.fromEntries(Object.entries(c.threads).map(([id, t]) => [id, t.messages[0].content]));

  it('a list that passes its snapshot files each thread under its own talk, never the previous one under the new id', () => {
    const { c } = session([
      thread('text of A'), list(rows, 'A'),
      list(rows, 'B'), thread('text of B'),
      list(rows, 'C'), thread('text of C'),
    ]);
    expect(texts(c!)).toEqual({ A: 'text of A', B: 'text of B', C: 'text of C' });
  });

  it('on connect the list comes before the live thread, and the thread is saved when it lands', () => {
    // surface sends the list straight to the socket and the snapshot through its queue.
    const { c } = session([list(rows, 'A'), thread('text of A')]);
    expect(texts(c!)).toEqual({ A: 'text of A' });
  });

  it('a thread that arrives before its list is filed under that list\'s talk', () => {
    const { c } = session([thread('text of A'), list(rows, 'A'), thread('text of B'), list(rows, 'B')]);
    expect(texts(c!)).toEqual({ A: 'text of A', B: 'text of B' });
  });

  it('a repeated list (the probe, one per @jarvis step) keeps the owner', () => {
    const { s } = session([thread('text of A'), list(rows, 'A'), list(rows, 'A')]);
    expect(s.owner).toBe('A');
  });
});

describe('the copy is bounded by bytes', () => {
  const bytes = (c: Copy) => new TextEncoder().encode(JSON.stringify(c)).length;
  const rows = Array.from({ length: 12 }, (_, i) => row(`t${i}`));
  const big = 'x'.repeat(MAX_MESSAGE_CHARS * 3);

  it('clips one huge message, and says it was clipped', () => {
    const { c } = session([thread('hello', big), list(rows, 't0')]);
    const kept = c!.threads.t0.messages[1].content;
    expect(kept.length).toBeLessThan(MAX_MESSAGE_CHARS + 10);
    expect(kept.endsWith('…')).toBe(true);
    expect(c!.threads.t0.messages[0].content).toBe('hello');
  });

  it('clips a huge tool result in a message', () => {
    const msg = { id: 'a', role: 'assistant', content: 'ok', tools: [{ id: 'x', name: 'shell', args: '{}', result: big }] };
    const { c } = session([f('MESSAGES_SNAPSHOT', { messages: [msg] }), list(rows, 't0')]);
    expect(c!.threads.t0.messages[0].tools![0].result!.length).toBeLessThan(MAX_MESSAGE_CHARS + 10);
  });

  it('drops the oldest threads until the whole copy is under the cap, keeping the newest', () => {
    let s = initialTalk;
    let c: Copy | null = null;
    rows.forEach((r, i) => {
      for (const ev of [thread(...Array(20).fill('x'.repeat(MAX_MESSAGE_CHARS - 1))), list(rows, r.id)]) {
        const prev = s;
        s = reduce(s, ev);
        c = nextCopy(c, prev, s, ev, 1000 + i) ?? c;
      }
    });
    expect(bytes(c!)).toBeLessThanOrEqual(MAX_COPY_BYTES);
    expect(Object.keys(c!.threads).length).toBeGreaterThan(0);
    expect(Object.keys(c!.threads)).toContain('t11');
    expect(Object.keys(c!.threads)).not.toContain('t0');
  });

  it('writes nothing when a list repeats and the copy would read the same', () => {
    const { s, c, writes } = session([thread('hello', 'hi'), list(rows, 't0')], initialTalk, null, 1000);
    expect(writes).toBe(1);
    const ev = list(rows, 't0');
    expect(nextCopy(c, s, reduce(s, ev), ev, 2000)).toBeNull();
  });

  it('removes copies left under an old token or address, and only keys with our prefix', () => {
    const b = box({
      [`${COPY_PREFIX}old1`]: '{}', [`${COPY_PREFIX}mine`]: '{}', 'oj-talk-copy-v0:x': '{}', 'oj-settings': '{}',
    });
    dropOtherCopies(b, `${COPY_PREFIX}mine`);
    expect(Object.keys(b.store).sort()).toEqual([`${COPY_PREFIX}mine`, 'oj-settings', 'oj-talk-copy-v0:x'].sort());
  });
});
