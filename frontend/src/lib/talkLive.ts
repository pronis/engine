// The owner build's one Talk socket, opened when the app starts rather than when the Talk page
// mounts: the approvals bell, the dock's approvals list and the "Approval waiting" notification
// then work from every page. Reached only through dynamic imports once the door has said the
// person is the box's owner (ownerGate.ts), so a guest's app never opens it.
import { useSyncExternalStore } from 'react';
import { approvalsOverTalk } from './ownerGate';
import { getApiKey, getBase } from './api';
import { doorToken, isSiteDoor } from './door';
import { doorOf } from './androidUpdate';
import type { PendingApproval } from './api';
import { ANSWER_READY_TITLE, notifyWhenAway } from './answer-notify';
import { registry } from './sources';
import {
  approvalFrame, closeView, connectTalk, initialTalk, reduce, reopen, talkSocketUrl, untold, untoldQuestions,
  type Frame, type LinkStatus, type TalkLink, type TalkState,
} from './talk';
import { copyKey, dropOtherCopies, loadCopy, nextCopy, openSaved, PAGE_COPY_FAMILY, saveCopy, seedTalk, type Copy } from './talkCopy';

export interface TalkLive {
  talk: TalkState;
  status: LinkStatus;
  reason: string;
}

let live: TalkLive = { talk: initialTalk, status: 'connecting', reason: '' };
let link: TalkLink | null = null;
// The door address the open socket was made for.
let linkBase: string | undefined;
const listeners = new Set<() => void>();
// Pages that ask the box over this socket for something other than Talk (prospects.ts): a frame one
// of them claims never reaches the Talk thread, where a stray reply or refusal would read as an error.
const takers = new Set<(frame: Frame) => boolean>();
const enders = new Set<() => void>();
// Approval ids already told about: one notification per id for the life of the app.
const told = new Set<string>();
const toldQuestions = new Set<string>();

// The Android shell's background listener (MainActivity.KeepAlive); absent elsewhere. Where it
// exists it tells approvals itself, so the page stays quiet and nothing rings twice.
const keepAlive = () => (window as unknown as { HaiKeepAlive?: { start(url: string): void; stop?(): void; asked?(): void } }).HaiKeepAlive;
// A question asked from this app and not yet answered: only its answer is told, never the turns
// the owner runs at his desk in the cockpit.
let asked = false;
// How far the @jarvis turn on screen was when its talk was last drawn (talk.ts `reopen`).
let viewedSteps: number | null = null;
// The phone's saved copy of the talks, kept for this box (talkCopy.ts); null where storage is absent.
let copy: Copy | null = null;
let copyAt: string | null = null;
const storage = (): Storage | null => (typeof localStorage === 'undefined' ? null : localStorage);

/** Where an answer to a question asked here is told once it ends: nowhere while Talk is on screen;
 * by the Android listener while the app is in the background (the page may be frozen); by a
 * system notification from the page where no listener exists; in the app's notifications while
 * another page is shown. */
export function answerTold(on: { hidden: boolean; talkShown: boolean; listener: boolean }): 'none' | 'system' | 'feed' {
  if (on.hidden) return on.listener ? 'none' : 'system';
  return on.talkShown ? 'none' : 'feed';
}

function tellAnswer(talk: TalkState): void {
  const name = talk.talks.find((t) => t.id === talk.current)?.title || 'Talk';
  const where = answerTold({
    hidden: document.visibilityState === 'hidden',
    talkShown: window.location.pathname === '/talk',
    listener: !!keepAlive(),
  });
  if (where === 'system') void notifyWhenAway(ANSWER_READY_TITLE, name);
  else if (where === 'feed') {
    void import('./store').then(({ useAppStore }) =>
      useAppStore.getState().pushNotification({ source: 'answer', talk: name, at: Date.now() }));
  }
}

function set(next: TalkLive): void {
  const before = live.talk.pending;
  const questions = live.talk.questions;
  const answering = live.talk.replying;
  live = next;
  if (asked && answering && !next.talk.replying) {
    asked = false;
    tellAnswer(next.talk);
  }
  if (next.talk.pending !== before) {
    // Only where Talk feeds the bell: a desktop owner's bell reads the computer's own engine.
    if (!keepAlive() && approvalsOverTalk()) for (const n of untold(next.talk.pending, told)) void notifyWhenAway(n.title, n.body, 'pronis-approval');
    // The bell and the dock read the approvals source; it re-reads from here at once.
    void registry.refresh('approvals');
  }
  if (next.talk.questions !== questions && !keepAlive() && approvalsOverTalk()) {
    // A session's question id is the same every time it asks: an answered one must ring again.
    for (const id of toldQuestions) if (!next.talk.questions.some((q) => q.id === id)) toldQuestions.delete(id);
    for (const n of untoldQuestions(next.talk.questions, toldQuestions)) void notifyWhenAway(n.title, n.body, 'pronis-approval');
  }
  for (const l of listeners) l();
}

/** Open the socket once; a later call for the same door (or none) does nothing, one for another
 * door closes the old socket first. On Android it also hands the address to the shell's
 * background listener, which notifies approvals once the system has frozen this page. */
export function startTalk(given?: string): void {
  if (link && (given === undefined || given === linkBase)) return;
  if (link) {
    clearSession();
    set({ talk: initialTalk, status: 'connecting', reason: '' });
  }
  const base = given ?? getBase();
  // A friend's website serves no websocket: no socket, no background listener, no retry loop. Chat is plain HTTP and works without it.
  if (doorToken() && isSiteDoor(doorOf(base))) {
    set({ ...live, status: 'refused', reason: 'Not available through a website sign-in' });
    return;
  }
  let url: string;
  try {
    url = talkSocketUrl(base);
  } catch {
    set({ ...live, status: 'refused', reason: 'No door address in this build' });
    return;
  }
  try {
    keepAlive()?.start(url);
  } catch {
    // a bridge error never stops the page's own socket
  }
  const store = storage();
  if (store) {
    copyAt = copyKey(base, getApiKey());
    copy = loadCopy(store, copyAt);
    dropOtherCopies(store, copyAt);
    set({ ...live, talk: seedTalk(copy) });
  }
  linkBase = base;
  link = connectTalk(
    url,
    (frame) => {
      for (const take of takers) {
        try {
          if (take(frame)) return;
        } catch {
          // a page's reader never stops Talk from reading the frame
        }
      }
      // A live open is a new ask, even under an id still listed (the last one was cancelled with Esc).
      if (frame?.name === 'question.open') toldQuestions.delete(String(frame.value?.id));
      const prev = live.talk;
      const talk = reduce(prev, frame);
      const kept = store && copyAt ? nextCopy(copy, prev, talk, frame, Date.now()) : null;
      if (kept && store && copyAt) {
        copy = kept;
        saveCopy(store, copyAt, kept);
      }
      const again = reopen(talk, frame, viewedSteps);
      viewedSteps = again.viewed;
      set({ ...live, talk });
      if (again.open) sendTalk({ type: 'talk.open', id: again.open });
    },
    (status, reason) => set({ ...live, status, reason }),
  );
}

// Everything one door's session kept, so the next session (another door, or a later yes) starts clean.
function clearSession(): void {
  link?.close();
  link = null;
  linkBase = undefined;
  copy = null;
  copyAt = null;
  told.clear();
  toldQuestions.clear();
  asked = false;
  viewedSteps = null;
  const store = storage();
  if (store) dropOtherCopies(store, '', PAGE_COPY_FAMILY);
  for (const end of enders) end();
}

/** Close the socket and forget the thread: the door no longer says this is the owner's app. The Android shell's background listener is stopped too, and forgets its address, or it would reconnect to the old door until uninstall. */
export function stopTalk(): void {
  clearSession();
  try {
    keepAlive()?.stop?.();
  } catch {
    // a bridge error never stops the page
  }
  set({ talk: initialTalk, status: 'connecting', reason: '' });
}

export function sendTalk(frame: Frame): boolean {
  // The saved copy of the talk shows while the box answers, or while it cannot.
  if (frame.type === 'talk.open') set({ ...live, talk: openSaved(live.talk, copy, String(frame.id)) });
  const sent = link?.send(frame) ?? false;
  if (sent && (frame.type === 'chat' || frame.type === 'chat.regenerate')) {
    asked = true;
    try {
      keepAlive()?.asked?.();
    } catch {
      // a bridge error never stops the question
    }
  }
  return sent;
}

/** Back to the live talk from one being read: nothing to ask the box, the live thread was never left.
 * With the box away the live talk shows its own saved copy, labelled, not what was open before. */
export function leaveView(): void {
  const talk = closeView(live.talk);
  set({ ...live, talk: live.status === 'live' || !talk.current ? talk : openSaved(talk, copy, talk.current) });
}

export function answerApproval(id: string, decision: 'approve' | 'deny'): boolean {
  return sendTalk(approvalFrame(id, decision));
}

/** Claim frames before Talk reads them, and hear when the session ends (`end`), so what one
 * door's box said is not shown for the next; returns the release. */
export function takeFrames(take: (frame: Frame) => boolean, end?: () => void): () => void {
  takers.add(take);
  if (end) enders.add(end);
  return () => {
    takers.delete(take);
    if (end) enders.delete(end);
  };
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const currentTalk = (): TalkLive => live;

/** The key of another page's copy for this session's box (`prefix` names the page); null with no session. */
export const copyKeyFor = (prefix: string): string | null => (linkBase ? copyKey(linkBase, getApiKey(), prefix) : null);

export function useTalkLive(): TalkLive {
  return useSyncExternalStore(subscribe, currentTalk);
}

const TIERS = ['trivial', 'low', 'medium', 'high'] as const;

/** The main engine's pending approvals in the dock's row shape, or an error while the socket is
 * down: an unread queue must show as unreachable, never as empty. */
export function pendingApprovals(): PendingApproval[] {
  if (live.status !== 'live') throw new Error(live.reason || 'Talk is not connected');
  return live.talk.pending.map((a) => {
    const r: Frame = a.row ?? {};
    return {
      id: a.id,
      action_type: String(r.action_type || a.what),
      description: String(r.description || (a.who ? `${a.what} · ${a.who}` : a.what)),
      payload: r.payload && typeof r.payload === 'object' ? r.payload : {},
      permission_key: String(r.permission_key ?? ''),
      tier: TIERS.includes(r.tier) ? r.tier : 'medium',
      status: 'pending',
      created_at: String(r.created_at || new Date().toISOString()),
      expires_at: String(r.expires_at ?? ''),
    };
  });
}
