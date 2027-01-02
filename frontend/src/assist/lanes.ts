// Where a question asked to the assistant panel goes. The box's owner asks in Talk, the cockpit's
// own thread, over the door's socket; a guest asks as the app's chat does, and the talk is kept
// among the app's chats. Both hand back the answer as it is written.
import { approveAction, denyAction, fetchModels, fetchPendingApprovals, getBase } from '../lib/api';
import { doorOf } from '../lib/androidUpdate';
import { doorToken, isSiteDoor } from '../lib/door';
import { isOwner, ownerBase, refreshOwner } from '../lib/ownerGate';
import { answerAfter, readNotice, streamChat } from '../lib/sse';
import { generateId, useAppStore } from '../lib/store';
import {
  approvalFrame, approvalOf, chatFrame, connectTalk, initialTalk, lastAsked, reduce, stopFrame, talkSocketUrl,
  type LinkStatus, type TalkApproval, type TalkState,
} from '../lib/talk';

export interface Turn {
  /** the answer so far */
  text: (text: string) => void;
  /** what it is doing, in words */
  status: (line: string) => void;
  /** calls that wait for a yes or a no */
  approvals: (pending: TalkApproval[]) => void;
}

export interface Lane {
  /** Resolves once the answer is whole; an abort stops it at its source. */
  ask(question: string, turn: Turn, signal: AbortSignal): Promise<void>;
  decide(id: string, yes: boolean): Promise<void>;
  /** the page of the app that holds this talk; null when nothing was asked yet */
  page(): string | null;
  close(): void;
}

const AWAY = 'Your Pronis does not answer. Check that the computer is on and this phone can reach it.';
const CONNECT_MS = 10_000;
const START_MS = 15_000;
const STOP_MS = 5_000;
const APPROVALS_MS = 2_000;

/** `web_search` as a person reads it. */
const toolLine = (name: string): string => `Using ${name.replace(/_/g, ' ')}`;

export function ownerLane(base: string, asked: () => void = () => {}): Lane {
  let talk: TalkState = initialTalk;
  let status: LinkStatus = 'connecting';
  let reason = '';
  const watchers = new Set<() => void>();
  const changed = () => watchers.forEach((w) => w());
  const link = connectTalk(
    talkSocketUrl(base),
    (frame) => { talk = reduce(talk, frame); changed(); },
    (next, why) => { status = next; reason = why; changed(); },
  );

  /** Resolves when `test` holds; rejects on an abort, or with `late` after `ms`. */
  const until = (test: () => boolean, signal: AbortSignal, ms?: number, late = '') => new Promise<void>((resolve, reject) => {
    const end = (err?: Error) => {
      watchers.delete(look);
      clearTimeout(timer);
      signal.removeEventListener('abort', stop);
      if (err) reject(err); else resolve();
    };
    const look = () => { try { if (test()) end(); } catch (err) { end(err as Error); } };
    const stop = () => end(new DOMException('stopped', 'AbortError'));
    const timer = ms === undefined ? undefined : setTimeout(() => end(new Error(late)), ms);
    watchers.add(look);
    signal.addEventListener('abort', stop);
    if (signal.aborted) stop(); else look();
  });

  return {
    async ask(question, turn, signal) {
      await until(() => {
        if (status === 'refused') throw new Error(reason || AWAY);
        return status === 'live' && talk.thread !== undefined;
      }, signal, CONNECT_MS, AWAY);
      // One just stopped takes a moment to end.
      await until(() => !talk.replying, signal, STOP_MS, 'Pronis is still writing another answer. Ask again once it ends.');
      const from = talk.messages.length;
      talk = { ...talk, error: undefined };
      // The phone reads the answer out, so the computer does not (surface gateway.run_chat).
      if (!link.send({ ...chatFrame(talk.messages, question), speak: false })) throw new Error(AWAY);
      asked();
      const reply = () => {
        const at = lastAsked(talk.messages);
        return at < from ? [] : talk.messages.slice(at + 1).filter((m) => m.role === 'assistant');
      };
      const show = () => {
        const parts = reply();
        turn.text(parts.map((m) => m.content).filter(Boolean).join('\n\n'));
        const running = parts.flatMap((m) => m.tools ?? []).find((t) => t.result === null);
        turn.status(running ? toolLine(running.name) : '');
        turn.approvals(talk.pending);
      };
      const failed = () => { if (talk.error) throw new Error(talk.error); };
      watchers.add(show);
      try {
        await until(() => { failed(); return talk.replying || reply().length > 0; }, signal, START_MS, AWAY);
        // A lost link comes back by itself, with the whole talk and whether it is still being written.
        await until(() => { failed(); return status === 'live' && !talk.replying; }, signal);
        show();
      } catch (err) {
        if (signal.aborted) link.send(stopFrame());
        throw err;
      } finally {
        watchers.delete(show);
      }
    },
    async decide(id, yes) {
      if (!link.send(approvalFrame(id, yes ? 'approve' : 'deny'))) throw new Error('Not sent: the connection dropped.');
    },
    page: () => '/talk',
    close: () => link.close(),
  };
}

export function guestLane(): Lane {
  let chat: string | null = null;
  const store = () => useAppStore.getState();
  const model = async (): Promise<string> => {
    if (!store().selectedModel) store().setModels(await fetchModels());
    if (!store().selectedModel) throw new Error('This Pronis offers no model right now. Its computer may be off.');
    return store().selectedModel;
  };
  return {
    async ask(question, turn, signal) {
      const using = await model();
      const { temperature, maxTokens } = store().settings;
      const id = (chat ??= store().createConversation(using));
      store().addMessage(id, { id: generateId(), role: 'user', content: question, timestamp: Date.now() });
      const messages = store().messages.filter((m) => m.content).map(({ role, content }) => ({ role, content }));
      // Its place is taken now: a follow-up sent in the app before this answer ends comes after it.
      const slot = generateId();
      store().addMessage(id, { id: slot, role: 'assistant', content: '', timestamp: Date.now(), answering: true });
      let text = '';
      let whole = false;
      // A call waiting for a yes holds the stream still, so it is asked for beside it.
      const poll = setInterval(() => {
        fetchPendingApprovals().then(
          (rows) => { if (!whole) turn.approvals(rows.map((r) => approvalOf(r.id, { ...r }))); },
          () => {},
        );
      }, APPROVALS_MS);
      try {
        for await (const ev of streamChat({ model: using, messages, stream: true, temperature, max_tokens: maxTokens }, signal)) {
          const notice = readNotice(ev);
          if (notice?.kind === 'error') throw new Error(notice.message);
          if (ev.event === 'restart') text = '';
          else if (notice) turn.status(notice.message);
          else if (ev.event === 'tool_call_start' || ev.event === 'tool_call_progress') {
            const data = JSON.parse(ev.data);
            if (ev.event === 'tool_call_start') text = answerAfter(text, ev.event);
            turn.status(ev.event === 'tool_call_progress' && typeof data.text === 'string' ? data.text : toolLine(String(data.tool)));
          } else if (ev.event === 'tool_call_end') turn.status('');
          else if (!ev.event) {
            const part = JSON.parse(ev.data)?.choices?.[0]?.delta?.content;
            if (part) { text = answerAfter(text, undefined, part); turn.status(''); }
          }
          turn.text(text);
        }
        whole = true;
      } finally {
        whole = whole || signal.aborted;
        clearInterval(poll);
        turn.approvals([]);
        store().updateMessage(id, slot, { content: text, answering: undefined, ...(whole && text ? {} : { interrupted: true }) });
      }
      if (!text.trim()) throw new Error('No answer came back. Ask again.');
    },
    decide: (id, yes) => (yes ? approveAction(id) : denyAction(id)),
    page: () => (chat ? `/chat/${chat}` : null),
    // An answer still coming is finished and kept: the panel only stops showing it.
    close: () => {},
  };
}

/** The lane this phone's person has; the door says who is the owner. A website's door has no socket. */
export async function openLane(asked?: () => void): Promise<Lane> {
  // No answer is not "a guest": an owner's question would land in the wrong talk, with nothing said.
  const said = await refreshOwner();
  const owner = said ?? isOwner();
  if (said === null && !owner) throw new Error(AWAY);
  const base = ownerBase() ?? getBase();
  return owner && !(doorToken() && isSiteDoor(doorOf(base))) ? ownerLane(base, asked) : guestLane();
}
