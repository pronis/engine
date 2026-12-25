import { useState, useMemo, useSyncExternalStore } from 'react';
import { WAITING_MARK } from '../../lib/chat-error';
import { savedLang } from '../../lib/guestGuide';
import { INTERRUPTED_NOTE, RUN_AGAIN } from '../../lib/chat-error';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { Copy, Check, Pencil, RotateCcw } from 'lucide-react';
import { AudioPlayer } from './AudioPlayer';
import { ToolCallCard } from './ToolCallCard';
import { ResearchTimeline } from './ResearchTimeline';
import { rehypeCitations } from '../../lib/rehype-citations';
import { XRayFooter } from './XRayFooter';
import { UiBlocks } from '../../lib/a2ui/render';
import { SpeakMessageButton } from './SpeakMessageButton';
import type { ChatMessage, Conversation } from '../../types';
import type { Lang } from '../../lib/guestGuide';
import { ReportAnswerButton } from '../ReviewConsent';
import { reportShown } from '../../lib/reviews';
import { stripThinkTags } from '../../lib/message-text';
import { attachedNames, classifyFile, splitComposed } from '../../lib/attachments';
import { picturesOf, picturesVersion, subscribePictures } from '../../lib/pictures';
import { AttachmentChip } from './AttachmentBar';

interface Props {
  message: ChatMessage;
  isLive?: boolean;
  /** Ask again: drops this answer and sends the question before it once more. */
  onRegenerate?: () => void;
  /** Send an edited question in place of this one, dropping everything after it. */
  onEdit?: (content: string) => void;
  /** Guest build only: the open chat and who to report to; absent elsewhere, so no report button. */
  report?: { door: string | null; conversation: Conversation; owner: string; lang: Lang };
}

function getTextContent(node: any): string {
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node);
  }
  if (Array.isArray(node)) {
    return node.map(getTextContent).join('');
  }
  if (node?.props?.children) {
    return getTextContent(node.props.children);
  }
  return '';
}

// Each block picks its own direction from its first strong character, so an
// Arabic paragraph next to English text renders right-to-left with its
// punctuation in place. Code blocks explicitly stay left-to-right.
const AUTO_DIR_TAGS = ['p', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'th', 'td'] as const;

const autoDirComponents = Object.fromEntries(
  AUTO_DIR_TAGS.map((Tag) => [
    Tag,
    ({ node: _node, ...props }: any) => <Tag dir="auto" {...props} />,
  ]),
);

// `live`: the answer is still streaming, so the block is not complete and offers no copy.
function CodeBlockPre({ children, live, ...props }: any) {
  const [copied, setCopied] = useState(false);
  const codeElement = Array.isArray(children) ? children[0] : children;
  const className = codeElement?.props?.className || '';
  const match = /language-([\w-]+)/.exec(className);
  const lang = match ? match[1] : '';
  const code = getTextContent(codeElement?.props?.children).replace(/\n$/, '');

  const handleCopy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div
      className="code-block-wrapper relative my-3"
      dir="ltr"
      style={{ borderRadius: 'var(--radius-md)', overflow: 'hidden' }}
    >
      <div
        className="flex items-center justify-between px-4 py-1.5 text-xs"
        style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-tertiary)' }}
      >
        <span className="font-mono">{lang || 'code'}</span>
        {!live && (
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 px-2 py-0.5 rounded transition-colors cursor-pointer"
          style={{ color: 'var(--color-text-tertiary)' }}
          onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--color-text-secondary)')}
          onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--color-text-tertiary)')}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          {copied ? 'Copied' : 'Copy'}
        </button>
        )}
      </div>
      <pre {...props} style={{ margin: 0, borderRadius: 0 }}>
        {children}
      </pre>
    </div>
  );
}

const footerButton =
  'p-1 rounded opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100 transition-opacity cursor-pointer';

function RegenerateButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={footerButton}
      style={{ color: 'var(--color-text-tertiary)' }}
      title="Regenerate answer"
      aria-label="Regenerate answer"
    >
      <RotateCcw size={14} />
    </button>
  );
}

// Only the typed part is edited; attached documents go again unchanged.
function UserMessageEditor({
  content,
  onSend,
  onCancel,
}: {
  content: string;
  onSend: (content: string) => void;
  onCancel: () => void;
}) {
  const { typed, attached } = splitComposed(content);
  const [draft, setDraft] = useState(typed);
  const ready = draft.trim().length > 0;
  return (
    <div className="flex justify-end mb-4">
      <div className="w-full max-w-[85%] flex flex-col gap-2">
        <textarea
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') onCancel();
          }}
          rows={Math.min(8, Math.max(2, draft.split('\n').length))}
          aria-label="Edit your question"
          className="w-full px-4 py-2.5 text-sm leading-relaxed resize-y outline-none"
          style={{
            background: 'var(--color-bg-secondary)',
            color: 'var(--color-text)',
            border: '1px solid var(--color-accent)',
            borderRadius: 'var(--radius-xl)',
          }}
        />
        {attached && (
          <div className="text-xs text-right" style={{ color: 'var(--color-text-tertiary)' }}>
            Attached documents are sent again unchanged.
          </div>
        )}
        <div className="flex justify-end gap-2">
          <button
            onClick={onCancel}
            className="px-3 py-1 text-xs rounded cursor-pointer"
            style={{ color: 'var(--color-text-secondary)' }}
          >
            Cancel
          </button>
          <button
            onClick={() => ready && onSend(draft.trim() + attached)}
            disabled={!ready}
            className="px-3 py-1 text-xs rounded cursor-pointer disabled:opacity-50 disabled:cursor-default"
            style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)' }}
          >
            Send
          </button>
        </div>
      </div>
    </div>
  );
}

function CopyMessageButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      onClick={handleCopy}
      className="p-1 rounded opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100 transition-opacity cursor-pointer"
      style={{ color: 'var(--color-text-tertiary)' }}
      title="Copy message"
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  );
}

const REMARK_PLUGINS = [remarkGfm, remarkMath];

export function MessageBubble({ message, isLive = false, onRegenerate, onEdit, report }: Props) {
  const isUser = message.role === 'user';
  const [editing, setEditing] = useState(false);
  useSyncExternalStore(subscribePictures, picturesVersion, picturesVersion);

  const cleanContent = useMemo(() => stripThinkTags(message.content), [message.content]);

  // Build a ref→source lookup once per render. Memoized so the rehype plugin
  // identity stays stable until the source list actually changes.
  const sourcesMap = useMemo(() => {
    const m = new Map<number, NonNullable<ChatMessage['researchSources']>[number]>();
    for (const s of message.researchSources ?? []) {
      if (typeof s.ref === 'number') m.set(s.ref, s);
    }
    return m;
  }, [message.researchSources]);

  // Guessing a code block's language tries every grammar: done once the text stops streaming.
  const rehypePlugins = useMemo(() => {
    const base: any[] = [[rehypeHighlight, { detect: !isLive }], rehypeKatex];
    if (sourcesMap.size > 0) base.push([rehypeCitations, { sources: sourcesMap }]);
    return base;
  }, [sourcesMap, isLive]);

  // Stable identity per streaming state, so blocks don't remount on every token.
  const mdComponents = useMemo(
    () => ({ ...autoDirComponents, pre: (p: any) => <CodeBlockPre {...p} live={isLive} /> }),
    [isLive],
  );

  // The chat re-renders every bubble on each streamed chunk; only a bubble whose text
  // changed parses its markdown again (a phone heated parsing the whole chat, 2026-12-24).
  const markdown = useMemo(
    () => (
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={rehypePlugins} components={mdComponents}>
        {cleanContent}
      </ReactMarkdown>
    ),
    [cleanContent, rehypePlugins, mdComponents],
  );

  if (isUser && editing && onEdit) {
    return (
      <UserMessageEditor
        content={message.content}
        onCancel={() => setEditing(false)}
        onSend={(content) => {
          setEditing(false);
          onEdit(content);
        }}
      />
    );
  }

  if (isUser) {
    // Only what was typed shows; the attached documents show as chips. Copy and
    // edit still work on the full content.
    const names = message.attachmentNames ?? attachedNames(message.content);
    const shown = names.length ? splitComposed(message.content).typed : message.content;
    // A kept picture shows itself; one that could not be stored shows its name.
    const pictures = picturesOf(message.id);
    const chips = names.filter((n) => !pictures.some((p) => p.name === n));
    return (
      <div className="group flex items-center justify-end gap-2 mb-4">
        {onEdit && (
          <button
            onClick={() => setEditing(true)}
            className="shrink-0 p-1 rounded opacity-50 hover:opacity-100 focus-visible:opacity-100 transition-opacity cursor-pointer"
            style={{ color: 'var(--color-text-tertiary)' }}
            title="Edit message"
            aria-label="Edit message"
          >
            <Pencil size={14} />
          </button>
        )}
        <div
          dir="auto"
          className="max-w-[85%] min-w-0 px-4 py-2.5 text-sm leading-relaxed"
          style={{
            background: 'var(--color-user-bubble)',
            color: 'var(--color-user-bubble-text)',
            borderRadius: 'var(--radius-xl) var(--radius-xl) var(--radius-sm) var(--radius-xl)',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {shown}
          {message.queued && (
            <div className="mt-1 text-xs" style={{ opacity: 0.7, whiteSpace: 'normal' }}>
              {WAITING_MARK[savedLang()]}
            </div>
          )}
          {pictures.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-2">
              {pictures.map((p, i) => (
                <img
                  key={`${i}-${p.name}`}
                  data-sent-picture
                  src={p.url}
                  alt={p.name}
                  title={p.name}
                  className="max-h-40 max-w-full rounded-md object-contain"
                />
              ))}
            </div>
          )}
          {chips.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-2" style={{ whiteSpace: 'normal' }}>
              {chips.map((name, i) => (
                <AttachmentChip
                  key={`${i}-${name}`}
                  attachment={{ name, kind: classifyFile(name) ?? 'document' }}
                  className=""
                  onBubble
                />
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="group mb-6">
      {/* Deep Research timeline (steps + status) */}
      {(message.isResearch || (message.researchTraces && message.researchTraces.length > 0)) && (
        <ResearchTimeline
          traces={message.researchTraces ?? []}
          isLive={isLive}
          hasContent={cleanContent.length > 0}
        />
      )}

      {/* Tool calls */}
      {message.toolCalls && message.toolCalls.length > 0 && (
        <div className="mb-3 flex flex-col gap-2">
          {message.toolCalls.map((tc) => (
            <ToolCallCard key={tc.id} toolCall={tc} />
          ))}
        </div>
      )}

      {/* Generated blocks — between the tool calls and the text they belong to */}
      {message.uiBlocks && message.uiBlocks.length > 0 && <UiBlocks blocks={message.uiBlocks} />}

      {/* Audio player (e.g. morning digest) */}
      {message.audio?.url && <AudioPlayer src={message.audio.url} />}

      {/* Assistant message */}
      {cleanContent && (
        <div className="prose max-w-none">
          {markdown}
        </div>
      )}

      {message.interrupted && (
        <div className="flex items-center gap-3 text-sm mb-1" style={{ color: 'var(--color-text-tertiary)' }}>
          <span>{INTERRUPTED_NOTE[savedLang()]}</span>
          {!isLive && onRegenerate && (
            <button
              onClick={onRegenerate}
              className="px-2 py-0.5 rounded-md cursor-pointer"
              style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
            >
              {RUN_AGAIN[savedLang()]}
            </button>
          )}
        </div>
      )}

      {/* Footer: copy + read aloud, then the x-ray line on the same row */}
      <div
        className="flex items-start gap-2 mt-1.5"
        style={{ borderTop: '1px solid var(--color-border-subtle)' }}
      >
        {!isLive && <CopyMessageButton content={cleanContent} />}
        {!isLive && onRegenerate && <RegenerateButton onClick={onRegenerate} />}
        {report && reportShown(report.door, message, isLive) && (
          <ReportAnswerButton conversation={report.conversation} message={message} owner={report.owner} lang={report.lang} />
        )}
        {!isUser && !isLive && (
          <SpeakMessageButton messageId={message.id} content={cleanContent} />
        )}
        <div className="flex-1 min-w-0 self-center">
          <XRayFooter
            usage={message.usage}
            telemetry={message.telemetry}
            isResearch={message.isResearch}
          />
        </div>
      </div>
    </div>
  );
}
