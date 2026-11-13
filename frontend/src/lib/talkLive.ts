// The owner build's one Talk socket, opened when the app starts rather than when the Talk page
// mounts: the approvals bell, the dock's approvals list and the "Approval waiting" notification
// then work from every page. Reached only through dynamic imports behind VITE_OWNER_TALK, so a
// friend's build carries none of it.
import { useSyncExternalStore } from 'react';
import { getBase } from './api';
import type { PendingApproval } from './api';
import { notifyWhenAway } from './answer-notify';
import { registry } from './sources';
import {
  approvalFrame, connectTalk, initialTalk, reduce, talkSocketUrl, untold,
  type Frame, type LinkStatus, type TalkLink, type TalkState,
} from './talk';

export interface TalkLive {
  talk: TalkState;
  status: LinkStatus;
  reason: string;
}

let live: TalkLive = { talk: initialTalk, status: 'connecting', reason: '' };
let link: TalkLink | null = null;
const listeners = new Set<() => void>();
// Approval ids already told about: one notification per id for the life of the app.
const told = new Set<string>();

function set(next: TalkLive): void {
  const before = live.talk.pending;
  live = next;
  if (next.talk.pending !== before) {
    for (const n of untold(next.talk.pending, told)) void notifyWhenAway(n.title, n.body);
    // The bell and the dock read the approvals source; it re-reads from here at once.
    void registry.refresh('approvals');
  }
  for (const l of listeners) l();
}

/** Open the socket once; later calls do nothing. */
export function startTalk(): void {
  if (link) return;
  let url: string;
  try {
    url = talkSocketUrl(getBase());
  } catch {
    set({ ...live, status: 'refused', reason: 'No door address in this build' });
    return;
  }
  link = connectTalk(
    url,
    (frame) => set({ ...live, talk: reduce(live.talk, frame) }),
    (status, reason) => set({ ...live, status, reason }),
  );
}

export function sendTalk(frame: Frame): boolean {
  return link?.send(frame) ?? false;
}

export function answerApproval(id: string, decision: 'approve' | 'deny'): boolean {
  return sendTalk(approvalFrame(id, decision));
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useTalkLive(): TalkLive {
  return useSyncExternalStore(subscribe, () => live);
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
