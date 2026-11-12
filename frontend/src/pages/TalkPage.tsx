import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { Check, List, Plus, Send, Square, X } from 'lucide-react';
import { MessageBubble } from '../components/Chat/MessageBubble';
import { getBase } from '../lib/api';
import { notifyWhenAway } from '../lib/answer-notify';
import type { ChatMessage, ToolCallInfo } from '../types';
import {
  TALK_MARK, approvalFrame, chatFrame, connectTalk, initialTalk, reduce, talkSocketUrl, untold,
  type LinkStatus, type TalkApproval, type TalkLink, type TalkMessage,
} from '../lib/talk';

const STATUS_WORDS: Record<LinkStatus, string> = {
  connecting: 'Connecting', live: 'Live', offline: 'Offline, retrying', refused: 'Not connected',
};

function toChatMessage(m: TalkMessage, i: number): ChatMessage {
  const toolCalls: ToolCallInfo[] = (m.tools ?? []).filter((t) => t.name !== 'thinking').map((t) => ({
    id: t.id, tool: t.name, arguments: t.args, status: t.result === null ? 'running' : 'success', result: t.result ?? undefined,
  }));
  return {
    id: m.id || `m${i}`, role: m.role === 'user' ? 'user' : 'assistant', content: m.content, timestamp: 0,
    ...(toolCalls.length ? { toolCalls } : {}),
  };
}

function ApprovalCard({ a, answering, onAnswer }: {
  a: TalkApproval; answering: boolean; onAnswer: (decision: 'approve' | 'deny') => void;
}) {
  const muted = { color: 'var(--color-text-secondary)' };
  return (
    <div className="mx-3 mb-2 p-3 rounded-lg text-sm" data-talk-approval={a.id}
      style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
      <div className="font-medium break-words">{a.what}</div>
      {a.who && <div className="text-xs" style={muted}>{a.who}</div>}
      {a.preview && <pre className="mt-1 text-xs whitespace-pre-wrap break-words max-h-40 overflow-y-auto">{a.preview}</pre>}
      {a.detail && <code className="block mt-1 text-xs break-all max-h-24 overflow-y-auto" style={muted}>{a.detail}</code>}
      <div className="flex gap-2 mt-2">
        <button onClick={() => onAnswer('approve')} disabled={answering} aria-label="Approve"
          className="flex-1 flex items-center justify-center gap-1 px-3 py-2 rounded-lg cursor-pointer disabled:opacity-40"
          style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}>
          <Check size={16} /> Approve
        </button>
        <button onClick={() => onAnswer('deny')} disabled={answering} aria-label="Deny"
          className="flex-1 flex items-center justify-center gap-1 px-3 py-2 rounded-lg cursor-pointer disabled:opacity-40"
          style={{ background: 'transparent', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
          <X size={16} /> Deny
        </button>
      </div>
    </div>
  );
}

export default function TalkPage() {
  const [talk, dispatch] = useReducer(reduce, initialTalk);
  const [status, setStatus] = useState<{ status: LinkStatus; reason: string }>({ status: 'connecting', reason: '' });
  const [draft, setDraft] = useState('');
  const [drawer, setDrawer] = useState(false);
  // Cards answered here and not yet resolved: their buttons wait, as the cockpit's do.
  const [answering, setAnswering] = useState<ReadonlySet<string>>(new Set());
  const link = useRef<TalkLink | null>(null);
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let url: string;
    try { url = talkSocketUrl(getBase()); } catch {
      setStatus({ status: 'refused', reason: 'No door address in this build' });
      return;
    }
    const l = connectTalk(url, dispatch, (s, reason) => setStatus({ status: s, reason }));
    link.current = l;
    return () => l.close();
  }, []);

  const shown = talk.view?.messages ?? talk.messages;
  useEffect(() => { if (list.current) list.current.scrollTop = list.current.scrollHeight; }, [shown]);

  // A talk read while an answer was coming becomes the live one when it ends, so Send lands in it.
  useEffect(() => {
    if (talk.view && !talk.replying) link.current?.send({ type: 'talk.open', id: talk.view.id });
  }, [talk.view, talk.replying]);

  // A new card while the app is away: one system notification per approval id.
  const told = useRef(new Set<string>());
  useEffect(() => {
    for (const n of untold(talk.pending, told.current)) void notifyWhenAway(n.title, n.body);
  }, [talk.pending]);

  const ask = useCallback((frame: Record<string, unknown>) => link.current?.send(frame), []);
  // A failed answer comes back as an error: the card is answerable again.
  useEffect(() => { if (talk.error) setAnswering(new Set()); }, [talk.error]);
  const answer = (id: string, decision: 'approve' | 'deny') => {
    if (ask(approvalFrame(id, decision))) setAnswering((prev) => new Set(prev).add(id));
  };
  const title = talk.talks.find((t) => t.id === (talk.view?.id ?? talk.current))?.title ?? 'New talk';
  const live = status.status === 'live';
  const submit = () => {
    if (talk.replying) { ask({ type: 'chat.stop' }); return; }
    const text = draft.trim();
    if (!text || !live || talk.view) return;
    if (ask(chatFrame(talk.messages, text))) setDraft('');
  };

  return (
    <div className="flex flex-col h-full min-w-0 overflow-hidden relative" data-talk={TALK_MARK}>
      <header className="flex items-center gap-2 px-3 py-2 shrink-0" style={{ borderBottom: '1px solid var(--color-border)' }}>
        <button onClick={() => { if (!drawer) ask({ type: 'talk.list' }); setDrawer(!drawer); }} aria-label="Talks" className="p-2 rounded-lg cursor-pointer" style={{ color: 'var(--color-text-secondary)' }}>
          <List size={18} />
        </button>
        <div className="min-w-0 flex-1">
          <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Talk</div>
          <div className="text-sm font-medium truncate" style={{ color: 'var(--color-text)' }}>{title}</div>
        </div>
        <span className="text-xs shrink-0" data-talk-status={status.status} style={{ color: live ? 'var(--color-success)' : 'var(--color-text-tertiary)' }}>
          {STATUS_WORDS[status.status]}{status.reason ? `: ${status.reason}` : ''}
        </span>
      </header>

      {drawer && (
        <div className="absolute inset-x-0 top-[57px] bottom-0 z-10 overflow-y-auto p-3" style={{ background: 'var(--color-bg)' }} data-talk-drawer>
          <button
            onClick={() => { ask({ type: 'talk.new' }); setDrawer(false); }}
            className="flex items-center gap-2 w-full px-3 py-2 mb-2 rounded-lg text-sm cursor-pointer"
            style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}
          >
            <Plus size={16} /> New talk
          </button>
          {talk.talks.map((t) => (
            <button
              key={t.id}
              onClick={() => { if (t.id !== talk.current) ask({ type: 'talk.open', id: t.id }); setDrawer(false); }}
              aria-current={t.id === (talk.view?.id ?? talk.current)}
              className="block w-full text-left px-3 py-2 mb-1 rounded-lg text-sm cursor-pointer"
              style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            >
              <span className="block truncate">{t.title}</span>
              <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{t.count} messages</span>
            </button>
          ))}
        </div>
      )}

      <div ref={list} className="flex-1 overflow-y-auto overflow-x-hidden min-h-0 px-4 py-4" data-talk-thread>
        {shown.length === 0 && (
          <p className="text-sm text-center mt-8" style={{ color: 'var(--color-text-secondary)' }}>Nothing said yet.</p>
        )}
        {shown.map((m, i) => (
          <MessageBubble key={m.id || i} message={toChatMessage(m, i)} isLive={!!m.open && !talk.view} />
        ))}
      </div>

      {talk.error && <p className="px-4 py-1 text-xs shrink-0" role="alert" style={{ color: 'var(--color-error)' }}>{talk.error}</p>}
      {talk.pending.length > 0 && (
        <div className="shrink-0 max-h-[45%] overflow-y-auto pt-2" data-talk-approvals>
          {talk.pending.map((a) => (
            <ApprovalCard key={a.id} a={a} answering={answering.has(a.id)} onAnswer={(d) => answer(a.id, d)} />
          ))}
        </div>
      )}
      {talk.view && (
        <p className="px-4 py-1 text-xs shrink-0" style={{ color: 'var(--color-text-secondary)' }}>
          Reading. The answer goes on; this talk takes over when it ends.
        </p>
      )}

      <form
        className="flex items-end gap-2 p-3 shrink-0"
        style={{ borderTop: '1px solid var(--color-border)' }}
        onSubmit={(e) => { e.preventDefault(); submit(); }}
      >
        <textarea
          value={draft}
          rows={1}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
            e.preventDefault();
            if (!talk.replying) submit();
          }}
          placeholder="Message the cockpit"
          className="flex-1 min-w-0 resize-none rounded-lg px-3 py-2 text-sm max-h-40"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
        />
        <button
          type="submit"
          title={talk.replying ? 'Stop' : 'Send'}
          aria-label={talk.replying ? 'Stop' : 'Send'}
          disabled={!talk.replying && (!draft.trim() || !live || !!talk.view)}
          className="p-2.5 rounded-lg cursor-pointer disabled:opacity-40"
          style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}
        >
          {talk.replying ? <Square size={18} /> : <Send size={18} />}
        </button>
      </form>
    </div>
  );
}
