import { useEffect, useRef, useState } from 'react';
import { Check, List, Plus, Send, Square, X } from 'lucide-react';
import { ArmedDelete } from '../components/ArmedDelete';
import { MessageBubble } from '../components/Chat/MessageBubble';
import type { ChatMessage, ToolCallInfo } from '../types';
import {
  TALK_MARK, answeringView, deleteFrame, editFrame, lastAsked, partsOf, shownMessages, stopping, submitFrame,
  type LinkStatus, type TalkApproval, type TalkMessage, type TalkPart,
} from '../lib/talk';
import { askWebNotifyPermission } from '../lib/answer-notify';
import { isAndroidApp } from '../lib/androidUpdate';
import { claimOpenFocus } from '../lib/start-route';
import { answerApproval, leaveView, sendTalk, startTalk, useTalkLive } from '../lib/talkLive';

const STATUS_WORDS: Record<LinkStatus, string> = {
  connecting: 'Connecting', live: 'Live', offline: 'Offline, retrying', refused: 'Not connected',
};

/** One bubble per stretch of a reply: the tools called at that point above the text written after them. */
function toChatMessage(m: TalkMessage, part: TalkPart, id: string): ChatMessage {
  const toolCalls: ToolCallInfo[] = part.tools.filter((t) => t.name !== 'thinking').map((t) => ({
    id: t.id, tool: t.name, arguments: t.args, status: t.result === null ? 'running' : 'success', result: t.result ?? undefined,
  }));
  return {
    id, role: m.role === 'user' ? 'user' : 'assistant', content: part.content, timestamp: 0,
    ...(toolCalls.length ? { toolCalls } : {}),
  };
}

function DeleteTalk({ disabled, onDelete }: { disabled: boolean; onDelete: () => void }) {
  return (
    <ArmedDelete
      label="Delete talk" title="Move this talk to the Trash" disabledTitle="The talk on screen cannot be deleted"
      disabled={disabled} size={15} className="shrink-0 px-2" onDelete={onDelete}
    />
  );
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
  const { talk, ...status } = useTalkLive();
  const [draft, setDraft] = useState('');
  const [drawer, setDrawer] = useState(false);
  // Cards answered here and not yet resolved: their buttons wait, as the cockpit's do.
  const [answering, setAnswering] = useState<ReadonlySet<string>>(new Set());
  const list = useRef<HTMLDivElement>(null);
  const [focusOnOpen] = useState(() => claimOpenFocus(import.meta.env.VITE_OWNER_TALK === '1' && isAndroidApp()));

  // The app opens the socket at start (App.tsx); this covers a page reached before that ran.
  useEffect(() => startTalk(), []);

  // A talk an @jarvis turn is writing: read-only, its steps arrive as it makes them (talkLive reopens it).
  const stoppable = answeringView(talk);
  const shown = shownMessages(talk);
  useEffect(() => { if (list.current) list.current.scrollTop = list.current.scrollHeight; }, [shown]);

  // A talk read while an answer was coming becomes the live one when it ends, so Send lands in it.
  // An @jarvis turn's talk is not taken over while it answers: its own end opens it.
  const viewId = talk.view?.id;
  const goLive = !!viewId && !talk.replying && !stoppable;
  useEffect(() => {
    if (goLive) sendTalk({ type: 'talk.open', id: viewId });
  }, [goLive, viewId]);

  const ask = sendTalk;
  // A failed answer comes back as an error: the card is answerable again.
  useEffect(() => { if (talk.error) setAnswering(new Set()); }, [talk.error]);
  const answer = (id: string, decision: 'approve' | 'deny') => {
    if (answerApproval(id, decision)) setAnswering((prev) => new Set(prev).add(id));
  };
  const title = talk.talks.find((t) => t.id === (talk.view?.id ?? talk.saved?.id ?? talk.current))?.title ?? 'New talk';
  const live = status.status === 'live';
  // Only the last question, between answers, in the live talk: surface's chat.regenerate.
  const canEdit = live && !talk.view && !talk.saved && !talk.replying;
  const asked = lastAsked(shown);
  const halt = stopping(talk);
  const submit = () => {
    const frame = submitFrame(talk, draft, live);
    if (frame && ask(frame) && frame.type === 'chat') {
      setDraft('');
      askWebNotifyPermission();
    }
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
            <div key={t.id} className="flex gap-1 mb-1 rounded-lg"
              style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
              <button
                data-talk-row
                onClick={() => {
                  // The live talk was never left on the box's side: only the phone's reading of another closes.
                  if (t.id !== talk.current) ask({ type: 'talk.open', id: t.id });
                  else leaveView();
                  setDrawer(false);
                }}
                aria-current={t.id === (talk.view?.id ?? talk.saved?.id ?? talk.current)}
                className="min-w-0 flex-1 text-left px-3 py-2 text-sm cursor-pointer"
                style={{ background: 'transparent', border: 'none', color: 'var(--color-text)' }}
              >
                <span className="block truncate">{t.title}</span>
                <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
                  {t.count} messages
                  {(t.answering || (t.id === talk.current && talk.replying)) && (
                    <span data-talk-answering style={{ color: 'var(--color-accent)' }}> · answering</span>
                  )}
                </span>
              </button>
              {/* surface replaces the live talk with a new one before deleting it; one being
                  read during an answer, or a new talk with no file yet, has nothing to delete. */}
              <DeleteTalk disabled={t.id === talk.current ? !t.updated : t.id === talk.view?.id} onDelete={() => ask(deleteFrame(t.id))} />
            </div>
          ))}
        </div>
      )}

      <div ref={list} className="flex-1 overflow-y-auto overflow-x-hidden min-h-0 px-4 py-4" data-talk-thread>
        {shown.length === 0 && (
          <p className="text-sm text-center mt-8" style={{ color: 'var(--color-text-secondary)' }}>Nothing said yet.</p>
        )}
        {shown.flatMap((m, i) => {
          const parts = partsOf(m);
          return parts.map((part, j) => (
            <MessageBubble key={`${m.id || i}:${j}`} message={toChatMessage(m, part, `${m.id || `m${i}`}:${j}`)}
              isLive={!!m.open && !talk.view && !talk.saved && j === parts.length - 1}
              onEdit={canEdit && i === asked && j === 0 ? (text) => { if (text.trim()) ask(editFrame(talk.messages, text.trim())); } : undefined} />
          ));
        })}
        {/* The turn saves its reply only when it ends: an open, empty reply stands in, as the live turn's does. */}
        {stoppable && (
          <MessageBubble message={{ id: 'pending-reply', role: 'assistant', content: '', timestamp: 0 }} isLive />
        )}
      </div>

      {talk.error && <p className="px-4 py-1 text-xs shrink-0" role="alert" style={{ color: 'var(--color-error)' }}>{talk.error}</p>}
      {talk.pending.length > 0 && (
        <div className="shrink-0 max-h-[45%] overflow-y-auto pt-2" data-talk-approvals>
          {talk.pending.map((a) => (
            <ApprovalCard key={a.id} a={a} answering={answering.has(a.id)} onAnswer={(d) => answer(a.id, d)} />
          ))}
        </div>
      )}
      {talk.saved && !live && (
        <p className="px-4 py-1 text-xs shrink-0" data-talk-saved style={{ color: 'var(--color-text-secondary)' }}>
          Saved copy from {new Date(talk.saved.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}. It is replaced when the box answers.
        </p>
      )}
      {talk.view && (
        <p className="px-4 py-1 text-xs shrink-0" style={{ color: 'var(--color-text-secondary)' }}>
          {stoppable
            ? 'Still answering this chat message: its tool calls show here as it makes them, its reply when it ends.'
            : 'Reading. The answer goes on; this talk takes over when it ends.'}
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
          // Opening the owner phone app lands in the live talk with the cursor in the box, as a message app does.
          autoFocus={focusOnOpen}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
            e.preventDefault();
            if (!halt) submit();
          }}
          placeholder="Message the cockpit"
          className="flex-1 min-w-0 resize-none rounded-lg px-3 py-2 text-sm max-h-40"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
        />
        <button
          type="submit"
          title={halt ? 'Stop' : 'Send'}
          aria-label={halt ? 'Stop' : 'Send'}
          disabled={!halt && (!draft.trim() || !live || !!talk.view || !!talk.saved)}
          className="p-2.5 rounded-lg cursor-pointer disabled:opacity-40"
          style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}
        >
          {halt ? <Square size={18} /> : <Send size={18} />}
        </button>
      </form>
    </div>
  );
}
