import { useRef, useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router';
import { MessageBubble } from './MessageBubble';
import { InputArea } from './InputArea';
import { StreamingDots } from './StreamingDots';
import { useAppStore } from '../../lib/store';
import { shouldAutoplayFinishedReply, useTtsStore } from '../../lib/tts';
import { stripThinkTags } from '../../lib/message-text';
import { Sparkles, Database, X, Check, Mail, Calendar, FolderOpen } from 'lucide-react';
import { listConnectors, startServerOAuth } from '../../lib/connectors-api';
import { connectLink, essentialsFor } from '../../lib/essentials';
import type { ConnectorInfo } from '../../types/connectors';
import { emptyChatHint, googleSignInLabel, googleTestUserNote, useGuestMode, webBuild } from '../../lib/guest';
import { savedLang } from '../../lib/guestGuide';
import { useApprovalCardDuringChat } from '../Dock/ApprovalsTab';
import { useReviewContext } from '../ReviewConsent';

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

export function ChatArea() {
  const activeId = useAppStore((s) => s.activeId);
  const messages = useAppStore((s) => s.messages);
  // Only the fields drawn here: each streamed chunk changes `content`, which must not re-render the chat.
  const isStreaming = useAppStore((s) => s.streamState.isStreaming);
  const streamingId = useAppStore((s) => s.streamState.conversationId);
  const streamHasText = useAppStore((s) => s.streamState.content !== '');
  const streamPhase = useAppStore((s) => s.streamState.phase);
  const resendFrom = useAppStore((s) => s.resendFrom);
  const conversations = useAppStore((s) => s.conversations);
  const navigate = useNavigate();
  const guestMode = useGuestMode();
  const listRef = useRef<HTMLDivElement>(null);
  const shouldAutoScroll = useRef(true);
  const wasStreaming = useRef(false);
  const lastScrollTop = useRef(0);
  const isCurrentChatStreaming = isStreaming && streamingId === activeId;
  useApprovalCardDuringChat(isCurrentChatStreaming);
  const review = useReviewContext();

  // Autoplay: speak a reply once it is finished, never while it streams -- a
  // partial sentence would be synthesized and then cut off by the next chunk.
  // autoSpokenId fences the message so re-renders cannot repeat it.
  const voiceOutputEnabled = useAppStore((s) => s.settings.voiceOutputEnabled);
  const voiceAutoplay = useAppStore((s) => s.settings.voiceAutoplay);
  // Probe the backend as soon as voice output is switched on. Without this the
  // first reply could never autoplay: `available` is only set by ensureHealth,
  // which until now ran solely from the per-message read-aloud button -- and
  // that button does not exist until a reply is already on screen.
  useEffect(() => {
    if (!voiceOutputEnabled) return;
    useTtsStore.getState().ensureHealth();
  }, [voiceOutputEnabled]);

  // Speak on the falling edge of a stream -- the moment a reply finishes -- and
  // never merely because a finished reply happens to be on screen. Opening the
  // app or switching conversations would otherwise read stale history aloud,
  // and browsers block that anyway: playback with no preceding user gesture is
  // rejected outright, so the failure would be silent in both senses.
  const streamingConversationRef = useRef<string | null>(null);
  useEffect(() => {
    const last = messages[messages.length - 1];
    const tts = useTtsStore.getState();
    const justFinished = shouldAutoplayFinishedReply(
      streamingConversationRef.current,
      activeId,
      isStreaming,
      last,
      tts.autoSpokenId,
    );
    streamingConversationRef.current = isCurrentChatStreaming ? activeId : null;

    if (!justFinished) return;
    if (!voiceOutputEnabled || !voiceAutoplay) return;

    if (!last || last.role !== 'assistant' || activeId === null) return;

    // Model loading may still be in flight when a fast reply completes. Wait
    // for the probe, then confirm that this is still the active finished reply.
    const completedConversationId = activeId;
    const completedMessageId = last.id;
    void tts.ensureHealth().then(() => {
      const app = useAppStore.getState();
      const currentTts = useTtsStore.getState();
      const currentLast = app.messages[app.messages.length - 1];
      if (app.activeId !== completedConversationId || app.streamState.isStreaming) return;
      if (!app.settings.voiceOutputEnabled || !app.settings.voiceAutoplay) return;
      if (currentLast?.id !== completedMessageId || currentTts.available !== true) return;
      if (currentTts.autoSpokenId === completedMessageId) return;

      const text = stripThinkTags(currentLast.content);
      if (!text) return;
      currentTts.markAutoSpoken(completedMessageId);
      void currentTts.speak(completedMessageId, text);
    });
  }, [activeId, messages, isStreaming, isCurrentChatStreaming, voiceOutputEnabled, voiceAutoplay]);

  // Check if any data sources are connected
  const [connectorList, setConnectorList] = useState<ConnectorInfo[] | null>(null);
  const hasConnectedSources = connectorList ? connectorList.some((c) => c.connected) : null;
  const [signingIn, setSigningIn] = useState(false);
  const [bannerDismissed, setBannerDismissed] = useState(false);

  useEffect(() => {
    listConnectors()
      .then(setConnectorList)
      .catch(() => setConnectorList(null));
  }, []);

  const essentials = connectorList ? essentialsFor(connectorList) : null;
  const signInWithGoogle = async () => {
    if (!essentials?.googleSignIn || signingIn) return;
    setSigningIn(true);
    try {
      await startServerOAuth(essentials.googleSignIn[0]);
      setConnectorList(await listConnectors());
    } catch {
      // Closed or timed out: the cards stay, so the user can try again.
    } finally {
      setSigningIn(false);
    }
  };

  useEffect(() => {
    // Sending a message always pins the view to the bottom, even if the
    // user had scrolled up to read earlier messages.
    if (isCurrentChatStreaming && !wasStreaming.current) {
      shouldAutoScroll.current = true;
    }
    wasStreaming.current = isCurrentChatStreaming;
    if (shouldAutoScroll.current && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, isCurrentChatStreaming]);

  // A picture that loads after its message (a made image, a stored one) grows
  // the list with no message change; the view follows it while pinned.
  useEffect(() => {
    const list = listRef.current;
    const content = list?.firstElementChild;
    if (!list || !content || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (shouldAutoScroll.current) list.scrollTop = list.scrollHeight;
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [messages.length === 0]);

  const handleScroll = () => {
    if (!listRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = listRef.current;
    const distance = scrollHeight - scrollTop - clientHeight;
    const scrolledUp = scrollTop < lastScrollTop.current;
    lastScrollTop.current = scrollTop;
    if (scrolledUp && distance >= 1) {
      // Any upward scroll away from the bottom stops autoscroll immediately,
      // so streaming content never fights the user (no jitter). Sub-1px
      // upward movement (elastic bounce settling at the bottom) is ignored.
      shouldAutoScroll.current = false;
    } else if (!scrolledUp) {
      // Re-engage when scrolled back to the bottom. < 2 rather than < 1:
      // at fractional zoom levels the at-bottom residual can reach 1px,
      // which would otherwise leave autoscroll permanently disengaged.
      shouldAutoScroll.current = distance < 2;
    }
  };

  const isEmpty = messages.length === 0 && !isCurrentChatStreaming;

  // the store keeps the open chat's live messages beside the saved list
  const conversation = conversations.find((c) => c.id === activeId);
  const shareable = conversation ? { ...conversation, messages } : undefined;

  return (
    <div className="flex flex-col h-full">
      {/* Data sources banner: an empty chat offers the same through its cards. */}
      {!isEmpty && hasConnectedSources === false && !bannerDismissed && (
        <div
          className="mx-4 mt-2 mb-2 flex items-center gap-3 px-4 py-3 rounded-lg text-sm shrink-0"
          style={{
            background: 'var(--color-accent-subtle)',
            border: '1px solid var(--color-border)',
          }}
        >
          <Database size={16} style={{ color: 'var(--color-accent)', flexShrink: 0 }} />
          <span style={{ color: 'var(--color-text-secondary)', flex: 1 }}>
            Connect your mail, calendar and files to get personalized answers.
          </span>
          <button
            onClick={() => navigate('/data-sources')}
            className="px-3 py-1 rounded text-xs font-medium cursor-pointer"
            style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}
          >
            Connect
          </button>
          <button
            onClick={() => setBannerDismissed(true)}
            className="p-1 rounded cursor-pointer"
            style={{ color: 'var(--color-text-tertiary)', background: 'transparent', border: 'none' }}
          >
            <X size={14} />
          </button>
        </div>
      )}
      <div
        ref={listRef}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto"
      >
        {isEmpty ? (
          <div className="flex flex-col items-center justify-center h-full px-4">
            <div
              className="w-12 h-12 rounded-2xl flex items-center justify-center mb-4"
              style={{ background: 'var(--color-accent-subtle)', color: 'var(--color-accent)' }}
            >
              <Sparkles size={24} />
            </div>
            <h2 className="text-xl font-semibold mb-2" style={{ color: 'var(--color-text)' }}>
              {getGreeting()}
            </h2>
            <p className="text-sm text-center max-w-sm mb-6" style={{ color: 'var(--color-text-secondary)' }}>
              {emptyChatHint(guestMode)}
            </p>

            {/* Essentials: mail, calendar and files, until all three are connected */}
            {essentials && essentials.cards.length > 0 && (
              <div className="flex flex-col items-center gap-3">
                <div className="flex flex-wrap justify-center gap-3">
                  {essentials.cards.map((card) => {
                    const Icon = { mail: Mail, calendar: Calendar, files: FolderOpen }[card.id];
                    const style = {
                      background: 'var(--color-bg-secondary)',
                      border: '1px solid var(--color-border)',
                      color: 'var(--color-text-secondary)',
                    };
                    const body = (
                      <>
                        <Icon size={14} style={{ color: 'var(--color-accent)' }} />
                        {card.label}
                        {card.connected
                          ? <Check size={14} aria-label="Connected" style={{ color: 'var(--color-text-tertiary)' }} />
                          : !essentials.googleSignIn && <span style={{ color: 'var(--color-accent)' }}>Connect</span>}
                      </>
                    );
                    const cls = 'flex items-center gap-2 px-4 py-2.5 rounded-lg text-xs transition-colors';
                    return card.connected || essentials.googleSignIn ? (
                      <div key={card.id} className={cls} style={{ ...style, opacity: card.connected ? 0.6 : 1 }}>{body}</div>
                    ) : (
                      <button
                        key={card.id}
                        onClick={() => navigate(connectLink(card.connectorId))}
                        className={`${cls} cursor-pointer`}
                        style={style}
                        onMouseEnter={(e) => (e.currentTarget.style.borderColor = 'var(--color-accent)')}
                        onMouseLeave={(e) => (e.currentTarget.style.borderColor = 'var(--color-border)')}
                      >
                        {body}
                      </button>
                    );
                  })}
                </div>
                {essentials.googleSignIn && (
                  <button
                    onClick={signInWithGoogle}
                    disabled={signingIn}
                    className="px-4 py-2 rounded-lg text-xs font-medium cursor-pointer"
                    style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none', opacity: signingIn ? 0.6 : 1 }}
                  >
                    {googleSignInLabel(savedLang(), webBuild(), signingIn)}
                  </button>
                )}
                {essentials.googleSignIn && googleTestUserNote(guestMode, import.meta.env, savedLang(), webBuild()) && (
                  <p className="text-xs text-center max-w-sm" style={{ color: 'var(--color-text-tertiary)' }}>
                    {googleTestUserNote(guestMode, import.meta.env, savedLang(), webBuild())}
                  </p>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="max-w-[var(--chat-max-width)] mx-auto px-4 py-6">
            {messages.map((msg, i) => {
              const isLastAssistant =
                i === messages.length - 1 && msg.role === 'assistant';
              // Any chat streaming holds both: a resend would wait behind it.
              const idle = !!activeId && !isStreaming;
              const asked = isLastAssistant
                ? messages.slice(0, i).reverse().find((m) => m.role === 'user')
                : undefined;
              return (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  isLive={isLastAssistant && isCurrentChatStreaming}
                  onRegenerate={
                    idle && asked ? () => resendFrom(activeId, asked.id, asked.content) : undefined
                  }
                  report={shareable ? { door: review.door, conversation: shareable, owner: review.owner, lang: review.lang } : undefined}
                  onEdit={
                    idle && msg.role === 'user'
                      ? (content) => resendFrom(activeId, msg.id, content)
                      : undefined
                  }
                />
              );
            })}
            {(() => {
              if (!isCurrentChatStreaming || streamHasText) return null;
              // For research messages the ResearchTimeline handles its own
              // pre-content loading state — suppress the generic dots.
              const last = messages[messages.length - 1];
              if (last?.role === 'assistant' && last.isResearch) return null;
              return (
                <div className="flex justify-start mb-4">
                  <StreamingDots phase={streamPhase} />
                </div>
              );
            })()}
          </div>
        )}
      </div>
      <InputArea />
    </div>
  );
}
