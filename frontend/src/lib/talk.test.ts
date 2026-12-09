import { describe, expect, it } from 'vitest';
import { MAX_CHAT, approvalFrame, chatFrame, deleteFrame, editFrame, lastAsked, initialTalk, partsOf, reduce, talkSocketUrl, untold, type Frame, type TalkState } from './talk';

const T = 'session-abc';
let seq = 0;
// Shapes from hai-surface state.py / translate.py / gateway.py.
const f = (type: string, rest: Frame = {}): Frame => ({ type, threadId: T, timestamp: 1, seq: ++seq, ...rest });
const custom = (name: string, value: Frame, extra: Frame = {}) => f('CUSTOM', { name, value, ...extra });
const run = (frames: Frame[], from: TalkState = initialTalk) => frames.reduce(reduce, from);

const snapshot = [
  f('STATE_SNAPSHOT', { snapshot: { avatar: { mode: 'idle' }, activity: {} } }),
  f('MESSAGES_SNAPSHOT', { messages: [
    { id: 'm1', role: 'user', content: 'hello' },
    { id: 'm2', role: 'assistant', content: 'hi there' },
    { role: 'note', content: 'cockpit only' },
  ] }),
];

describe('talkSocketUrl', () => {
  it('keeps the origin and swaps scheme and path', () => {
    expect(talkSocketUrl('https://host.ts.net:18710/agent')).toBe('wss://host.ts.net:18710/talk');
    expect(talkSocketUrl('http://127.0.0.1:18799/agent')).toBe('ws://127.0.0.1:18799/talk');
  });
});

describe('reduce', () => {
  it('draws the snapshot, leaving the cockpit notes out', () => {
    const s = run(snapshot);
    expect(s.messages.length).toBe(2);
    expect(s.messages.map((m) => m.content)).toEqual(['hello', 'hi there']);
  });

  it('follows a turn: user echo, flag, streamed reply with a tool, end', () => {
    const s0 = run(snapshot);
    expect(s0.messages.length).toBeGreaterThan(0);
    const s = run([
      f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: true }] }),
      f('TEXT_MESSAGE_START', { messageId: 'u3', role: 'user' }),
      f('TEXT_MESSAGE_CONTENT', { messageId: 'u3', delta: 'what time' }),
      f('TEXT_MESSAGE_END', { messageId: 'u3' }),
      f('TEXT_MESSAGE_START', { messageId: 'a4', role: 'assistant' }),
      f('TOOL_CALL_START', { toolCallId: 'c1', toolCallName: 'clock' }),
      f('TOOL_CALL_ARGS', { toolCallId: 'c1', delta: '{"tz":"x"}' }),
      f('TOOL_CALL_RESULT', { toolCallId: 'c1', content: '10:00' }),
      f('TEXT_MESSAGE_CONTENT', { messageId: 'a4', delta: 'It is ' }),
      f('TEXT_MESSAGE_CONTENT', { messageId: 'a4', delta: '10:00' }),
      f('TEXT_MESSAGE_END', { messageId: 'a4' }),
      f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: false }] }),
    ], s0);
    expect(s.messages.length).toBe(4);
    const reply = s.messages[3];
    expect(reply).toMatchObject({ content: 'It is 10:00', open: false });
    expect(reply.tools).toEqual([{ id: 'c1', name: 'clock', args: '{"tz":"x"}', result: '10:00', at: 0 }]);
    expect(s.messages[2].content).toBe('what time');
    expect(s.replying).toBe(false);
  });

  it('is replying while chat_turn is true and after a snapshot taken mid-turn', () => {
    expect(run([f('STATE_DELTA', { delta: [{ op: 'add', path: '/chat_turn', value: true }] })]).replying).toBe(true);
    expect(run([f('STATE_SNAPSHOT', { snapshot: { chat_turn: true, activity: {} } })]).replying).toBe(true);
  });

  it('drops a replayed feed already drawn, and the tool rows the snapshot holds', () => {
    const live = [
      f('TEXT_MESSAGE_START', { messageId: 'a9', role: 'assistant' }),
      f('TOOL_CALL_START', { toolCallId: 'c9', toolCallName: 'clock' }),
      f('TOOL_CALL_RESULT', { toolCallId: 'c9', content: 'ok' }),
    ];
    const s1 = run(live, run(snapshot));
    expect(s1.messages[2].tools?.length).toBe(1);
    // Reconnect: snapshot carries the reply with its tool, then the feed again, flagged replay.
    const again = run([
      f('STATE_SNAPSHOT', { snapshot: { activity: {} } }),
      f('MESSAGES_SNAPSHOT', { messages: [...s1.messages] }),
      ...live.map((e) => ({ ...e, replay: true })),
    ], s1);
    expect(again.messages.length).toBe(3);
    expect(again.messages[2].tools?.length).toBe(1);
  });

  it('drops a replayed event at or under the highest seq drawn', () => {
    const s = run([f('CUSTOM', { name: 'refused', value: { error: 'old' }, seq: 5 }), f('CUSTOM', { name: 'refused', value: { error: 'new' }, seq: 3, replay: true })]);
    expect(s.error).toBe('old');
  });

  it('reads the talk list, and a view while an answer is written', () => {
    const talks = [{ id: 't1', title: 'First', updated: '', count: 2 }, { id: 't2', title: 'Second', updated: 'x', count: 4 }];
    const s = run([custom('talk.list', { current: 't1', talks })]);
    expect(s.talks.length).toBe(2);
    expect(s.current).toBe('t1');
    const v = reduce(s, custom('talk.list', { current: 't1', talks, view: { id: 't2', messages: [{ id: 'x', role: 'user', content: 'old' }] } }));
    expect(v.view?.messages[0].content).toBe('old');
    expect(v.messages).toEqual(s.messages);
    expect(reduce(v, custom('talk.list', { current: 't2', talks })).view).toBeNull();
  });

  it('keeps the talk being read when the live thread is resent mid-answer (a reconnect or a resync)', () => {
    const talks = [{ id: 't1', title: 'First', updated: '', count: 2 }, { id: 't2', title: 'Second', updated: 'x', count: 4 }];
    const v = run([...snapshot, custom('talk.list', { current: 't1', talks, view: { id: 't2', messages: [{ id: 'x', role: 'user', content: 'old' }] } })]);
    const resent = reduce(v, f('MESSAGES_SNAPSHOT', { messages: [{ id: 'm1', role: 'user', content: 'hello' }] }));
    expect(resent.view?.id).toBe('t2');
    expect(resent.messages.map((m) => m.id)).toEqual(['m1']);
  });

  it('records where a reply stood when each tool began, and cuts it there', () => {
    const s = run([
      ...snapshot,
      f('TEXT_MESSAGE_START', { messageId: 'a5', role: 'assistant' }),
      f('TEXT_MESSAGE_CONTENT', { messageId: 'a5', delta: 'Let me look. ' }),
      f('TOOL_CALL_START', { toolCallId: 'c1', toolCallName: 'clock' }),
      f('TOOL_CALL_START', { toolCallId: 'c2', toolCallName: 'calendar' }),
      f('TEXT_MESSAGE_CONTENT', { messageId: 'a5', delta: 'It is ten.' }),
    ]);
    const reply = s.messages[s.messages.length - 1];
    expect(reply.tools?.map((t) => t.at)).toEqual([13, 13]);
    expect(partsOf(reply).map((p) => [p.tools.map((t) => t.id), p.content])).toEqual([
      [[], 'Let me look. '], [['c1', 'c2'], 'It is ten.'],
    ]);
  });

  it('cuts a saved reply on its rows\' `at`, and keeps a row without one above the text', () => {
    const tool = (id: string, at?: number) => ({ id, name: 't', args: '', result: 'r', ...(at === undefined ? {} : { at }) });
    const m = { id: 'm', role: 'assistant', content: 'abcdef', tools: [tool('a', 0), tool('b', 2), tool('c', 4)] };
    expect(partsOf(m).map((p) => [p.tools.map((t) => t.id), p.content])).toEqual([
      [['a'], 'ab'], [['b'], 'cd'], [['c'], 'ef'],
    ]);
    expect(partsOf({ ...m, tools: [tool('old')] }).map((p) => [p.tools.length, p.content])).toEqual([[1, 'abcdef']]);
    expect(partsOf({ id: 'e', role: 'assistant', content: '' })).toEqual([{ tools: [], content: '' }]);
  });

  it('shows a refusal and an error, and a failed list', () => {
    expect(run([custom('refused', { type: 'x', error: "principal 'phone' may not send 'x'" })]).error).toContain('may not send');
    expect(run([custom('error', { type: 'chat', error: 'boom' })]).error).toBe('boom');
    expect(run([custom('talk.list', { error: 'a reply is still coming' })]).error).toBe('a reply is still coming');
  });

  // Every socket gets every thread's run frames: a background agent's failed tick (threadId = the
  // agent) was drawn as the talk's error line, live and again in the feed a reconnect replays.
  it('shows a failed run of the live talk only, never another thread\'s', () => {
    const live = [f('MESSAGES_SNAPSHOT', { messages: [] })];
    expect(run([...live, f('RUN_ERROR', { message: 'boom' })]).error).toBe('boom');
    expect(run([...live, f('RUN_ERROR', { threadId: 'dreamer', message: 'tick failed' })]).error).toBeUndefined();
    expect(run([...live, f('RUN_ERROR', { threadId: 'dreamer', message: 'tick failed', replay: true })]).error).toBeUndefined();
  });

  it('counts approvals waiting from the snapshot, the activity rows and the custom events', () => {
    const s = run([f('STATE_SNAPSHOT', { snapshot: { activity: { 'approval-a1': { activityType: 'approval', status: 'pending' }, r: { activityType: 'run' } } } })]);
    expect(s.approvalsWaiting).toBe(1);
    const s2 = reduce(s, f('ACTIVITY_SNAPSHOT', { messageId: 'approval-b2', activityType: 'approval', content: { status: 'pending' } }));
    expect(s2.approvalsWaiting).toBe(2);
    const s3 = reduce(s2, custom('approval.resolved', { approval_id: 'a1', decision: 'approve' }));
    expect(s3.approvalsWaiting).toBe(1);
    expect(reduce(s3, f('ACTIVITY_DELTA', { messageId: 'approval-b2', activityType: 'approval', patch: [{ op: 'replace', path: '/status', value: 'deny' }] })).approvalsWaiting).toBe(0);
  });

  it('keeps each card details, as the engine nests them, and answers with the cockpit frame', () => {
    // An approval row as translate.py's _approval carries the engine's pending action.
    const row = { status: 'pending', approval_id: 'c3', description: 'run code',
      payload: { tool: 'code', agent: 'surface', arguments: { command: 'ls' }, preview: 'to a family member: hello' } };
    const s = run([
      f('STATE_SNAPSHOT', { snapshot: { activity: { 'approval-c3': { activityType: 'approval', ...row } } } }),
      custom('approval.requested', { approval_id: 'd4', tool: 'web_search', arguments: 'x'.repeat(500) }),
    ]);
    expect(s.pending.map((p) => p.id)).toEqual(['c3', 'd4']);
    expect(s.pending[0]).toMatchObject({ id: 'c3', what: 'code', who: 'surface', detail: '{"command":"ls"}', preview: 'to a family member: hello' });
    expect(s.pending[0].row?.description).toBe('run code');
    expect(s.pending[1].what).toBe('web_search');
    expect(s.pending[1].detail?.length).toBe(401);
    // A status-only change keeps the card it had.
    const kept = reduce(s, f('ACTIVITY_DELTA', { messageId: 'approval-c3', activityType: 'approval', patch: [{ op: 'replace', path: '/status', value: 'pending' }] }));
    expect(kept.pending.find((p) => p.id === 'c3')?.what).toBe('code');
    expect(approvalFrame('c3', 'approve')).toEqual({ type: 'approval', id: 'c3', decision: 'approve' });
    // The Android notification's buttons send this same frame (ApprovalCardTest.kt pins the text).
    expect(JSON.stringify(approvalFrame('a1b2c3', 'approve'))).toBe('{"type":"approval","id":"a1b2c3","decision":"approve"}');
    expect(reduce(s, custom('approval.failed', { id: 'c3', decision: 'approve', reason: 'HTTP 404' })).error)
      .toBe('The answer did not reach the engine: HTTP 404');
  });

  it('marks a stopped reply closed', () => {
    const s = run([f('TEXT_MESSAGE_START', { messageId: 'a1' }), custom('talk.stopped', { id: 'a1' })]);
    expect(s.messages[0]).toMatchObject({ stopped: true, open: false });
  });
});

describe('deleteFrame', () => {
  it('is the cockpit\'s talk.delete', () => {
    expect(deleteFrame('t9')).toEqual({ type: 'talk.delete', id: 't9' });
  });
});

describe('chatFrame', () => {
  it('sends every prior line, then the new one', () => {
    const s = run(snapshot);
    expect(chatFrame(s.messages, 'next')).toEqual({ type: 'chat', messages: [
      { role: 'user', content: 'hello' }, { role: 'assistant', content: 'hi there' }, { role: 'user', content: 'next' },
    ] });
  });

  it('carries only the last MAX_CHAT lines, as the cockpit does', () => {
    const long = Array.from({ length: 100 }, (_, i) => ({ id: `m${i}`, role: i % 2 ? 'assistant' : 'user', content: `line ${i}` }));
    const sent = chatFrame(long, 'next').messages;
    expect(sent).toHaveLength(MAX_CHAT + 1);
    expect(sent[0]).toEqual({ role: 'user', content: 'line 60' });
    expect(sent.at(-1)).toEqual({ role: 'user', content: 'next' });
  });
});

describe('editFrame', () => {
  const thread = [
    { id: 'u1', role: 'user', content: 'first' }, { id: 'a1', role: 'assistant', content: 'one' },
    { id: 'u2', role: 'user', content: 'second' }, { id: 'a2', role: 'assistant', content: 'two' },
    { id: 'n1', role: 'note', content: 'a note' },
  ];

  it('asks the edited last question again, in place of the old one and its answer', () => {
    expect(editFrame(thread, 'second, edited')).toEqual({ type: 'chat.regenerate', messages: [
      { role: 'user', content: 'first' }, { role: 'assistant', content: 'one' }, { role: 'user', content: 'second, edited' },
    ] });
  });

  it('names only the last question as editable', () => {
    expect(lastAsked(thread)).toBe(2);
    expect(lastAsked([{ id: 'a', role: 'assistant', content: 'hi' }])).toBe(-1);
  });
});

describe('untold', () => {
  it('tells each approval id once, with what and who', () => {
    const told = new Set<string>();
    const a = { id: 'a1', what: 'bash', who: 'coder' };
    expect(untold([a], told)).toEqual([{ title: 'Approval waiting', body: 'bash · coder' }]);
    expect(untold([a], told)).toEqual([]);
    expect(untold([a, { id: 'a2', what: 'shell_exec' }], told)).toEqual([{ title: 'Approval waiting', body: 'shell_exec' }]);
  });
});
