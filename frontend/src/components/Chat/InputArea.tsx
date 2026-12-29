import { getGuestMode, phoneBuild, sourceNoticesReady, touchOnly } from '../../lib/guest';
import { useState, useRef, useCallback, useEffect, useMemo } from 'react';
import { Send, Square, Paperclip, Search, Image as ImageIcon, Video as VideoIcon } from 'lucide-react';
import { toast } from 'sonner';
import { settleToolCalls, useAppStore, generateId } from '../../lib/store';
import { answerAfter, streamChat, streamResearch, readNotice } from '../../lib/sse';
import { ChatError, MODEL_DOWN, OFFLINE_NOTE, chatErrorFromBody, describeChatError, isOffline, unreachableOutcome, waitingOwnerNote } from '../../lib/chat-error';
import { savedLang } from '../../lib/guestGuide';
import { registry, useSource } from '../../lib/sources';
import { askWebNotifyPermission, notifyAnswerReady } from '../../lib/answer-notify';
import { toolWait, waitNotice } from '../../lib/wait-notice';
import { extractDocumentText, fetchSavings, transcribeAudio } from '../../lib/api';
import {
  ATTACH_ACCEPT,
  MAX_PICTURES,
  addAttachment,
  attachedNames,
  classifyFile,
  composeMessage,
  deepResearchFits,
  exceedsPasteLimit,
  readAttachment,
  removeAttachment,
  type Attachment,
} from '../../lib/attachments';
import { listConnectors, getSyncStatus } from '../../lib/connectors-api';
import { serializeToolCallArguments } from '../../lib/tool-call';
import { carryPictures, keepPictures, shrinkPicture, takeCarried, withPictures } from '../../lib/pictures';
import {
  audioFromCompletionChunk,
  engineFromCompletionChunk,
  modelDisplayName,
  modelNameFromCompletionChunk,
  resolveChatEngine,
} from '../../lib/chat-telemetry';
import { useReviewContext } from '../ReviewConsent';
import { BusyLine } from './QueueCard';
import { MicButton } from './MicButton';
import { TranscriptPreview } from './TranscriptPreview';
import { AttachmentChip, AttachStatus, PasteHint } from './AttachmentBar';
import { useSpeech } from '../../hooks/useSpeech';
import { videoAvailable } from '../../lib/media';
import { useWake, wakeRecorder } from '../../hooks/useWake';
import type {
  A2uiNode,
  ChatMessage,
  MessageTelemetry,
  ResearchSearchTrace,
  ResearchSource,
  TokenUsage,
  ToolCallInfo,
} from '../../types';

// While Deep Research is toggled on, poll connected sources for sync
// progress so we can surface "Searching over N items — sync in progress"
// next to the toggle. Polling is gated on `enabled` so toggling DR off
// stops the network chatter immediately.
function useResearchCorpusSync(enabled: boolean): {
  syncing: boolean;
  itemsSynced: number;
} {
  const [state, setState] = useState({ syncing: false, itemsSynced: 0 });

  useEffect(() => {
    if (!enabled) {
      setState({ syncing: false, itemsSynced: 0 });
      return;
    }
    let cancelled = false;

    const poll = async () => {
      try {
        const list = await listConnectors();
        const connected = list.filter((c) => c.connected);
        if (connected.length === 0) {
          if (!cancelled) setState({ syncing: false, itemsSynced: 0 });
          return;
        }
        const results = await Promise.all(
          connected.map(async (c) => {
            try {
              return await getSyncStatus(c.connector_id);
            } catch {
              return null;
            }
          }),
        );
        let syncing = false;
        let itemsSynced = 0;
        for (const r of results) {
          if (!r) continue;
          if (r.state === 'syncing') syncing = true;
          itemsSynced += r.items_synced ?? 0;
        }
        if (!cancelled) setState({ syncing, itemsSynced });
      } catch {
        // Network blip — leave previous state intact.
      }
    };

    poll();
    const interval = setInterval(poll, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [enabled]);

  return state;
}

// no hardware keyboard on a touch-only device (the phone app, the website opened on a phone): Enter is a newline there, the send button sends;
// keyCode 229 is Safari's Enter that confirms an IME candidate after compositionend, when isComposing already reads false
export const sendsOnEnter = (e: Pick<React.KeyboardEvent, 'key' | 'shiftKey'> & { nativeEvent: { isComposing: boolean; keyCode?: number } }): boolean =>
  e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229 && !touchOnly();

// flex-centred, because the phone's 44 px minimum size (index.css) leaves the icon in a block-level svg pinned to the left of the box
export const SEND_BUTTON_CLASS = 'flex items-center justify-center p-2 rounded-xl transition-colors shrink-0 cursor-pointer disabled:opacity-30 disabled:cursor-default';

/**
 * The server is known to be down. A desktop engine reads offline for the minutes it boots, so there
 * only once it has answered (a 503 counts); the phone's server is the door, which is either there or not.
 */
export function offlineKnown(seenOk: boolean): boolean {
  const api = registry.get('api');
  // MODEL_DOWN: the engine answered 503, so this is not a boot, whether or not it ever read ok
  return api.state === 'offline' && (phoneBuild() || api.detail === MODEL_DOWN || sourceNoticesReady(getGuestMode(), seenOk));
}

export function InputArea() {
  const input = useAppStore((s) => s.composerDraft);
  const setInput = useAppStore((s) => s.setComposerDraft);
  const acceptTranscript = useAppStore((s) => s.acceptTranscript);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const attachmentsRef = useRef(attachments);
  attachmentsRef.current = attachments;
  const [attachStatus, setAttachStatus] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const activeId = useAppStore((s) => s.activeId);
  const selectedModel = useAppStore((s) => s.selectedModel);
  // Two fields only: subscribing to all of streamState re-rendered the composer on every streamed chunk.
  const streamState = {
    isStreaming: useAppStore((s) => s.streamState.isStreaming),
    conversationId: useAppStore((s) => s.streamState.conversationId),
  };
  const review = useReviewContext();
  const messages = useAppStore((s) => s.messages);
  const speechEnabled = useAppStore((s) => s.settings.speechEnabled);
  const maxTokens = useAppStore((s) => s.settings.maxTokens);
  const pasteLimitTokens = useAppStore((s) => s.settings.pasteLimitTokens);
  const temperature = useAppStore((s) => s.settings.temperature);
  const createConversation = useAppStore((s) => s.createConversation);
  const addMessage = useAppStore((s) => s.addMessage);
  const updateLastAssistant = useAppStore((s) => s.updateLastAssistant);
  const setStreamState = useAppStore((s) => s.setStreamState);
  const resetStream = useAppStore((s) => s.resetStream);
  const modelLoading = useAppStore((s) => s.modelLoading);
  const modelsLoading = useAppStore((s) => s.modelsLoading);
  const deepResearch = useAppStore((s) => s.deepResearch);
  const setDeepResearch = useAppStore((s) => s.setDeepResearch);
  const imageMode = useAppStore((s) => s.imageMode);
  const setImageMode = useAppStore((s) => s.setImageMode);
  const videoMode = useAppStore((s) => s.videoMode);
  const setVideoMode = useAppStore((s) => s.setVideoMode);
  const videoShown = videoAvailable(useAppStore((s) => s.media));
  const corpusSync = useResearchCorpusSync(deepResearch);
  // Only a first question goes to Deep Research (`deepResearchFits`); later the chat answers.
  const researchShown = deepResearch && messages.length === 0;
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;

  const {
    state: speechState,
    error: speechError,
    clearError: clearSpeechError,
    available: speechAvailable,
    source: speechSource,
    interim: speechInterim,
    elapsedMs: speechElapsedMs,
    level: speechLevel,
    startRecording,
    stopRecording,
  } = useSpeech();

  // Abort in-flight stream when the user switches models mid-generation.
  // This prevents errors from trying to continue a stream with a stale model.
  const prevModelRef = useRef(selectedModel);
  useEffect(() => {
    if (prevModelRef.current !== selectedModel && streamState.isStreaming) {
      abortRef.current?.abort();
      resetStream();
      abortRef.current = null;
    }
    prevModelRef.current = selectedModel;
  }, [selectedModel, streamState.isStreaming, resetStream]);

  const micDisabled = !speechEnabled || !speechAvailable || streamState.isStreaming;
  const micReason: 'not-enabled' | 'no-backend' | 'streaming' | undefined =
    !speechEnabled ? 'not-enabled'
    : !speechAvailable ? 'no-backend'
    : streamState.isStreaming ? 'streaming'
    : undefined;

  // The one stop path: a press and a wake's quiet both end here, so the transcript is accepted alike.
  const stopAndAccept = useCallback(async () => {
    try {
      // The transcript lands in the draft as editable text; sending stays the user's click.
      acceptTranscript(await stopRecording());
    } catch {
      // Error is captured in useSpeech and shown by TranscriptPreview
    }
  }, [stopRecording, acceptTranscript]);

  const wakeEnabled = useAppStore((s) => s.settings.wakeEnabled);
  const wakeQuietS = useAppStore((s) => s.settings.wakeQuietS);
  const speechStateRef = useRef(speechState);
  speechStateRef.current = speechState;
  const micDisabledRef = useRef(true);
  micDisabledRef.current = !speechEnabled || !speechAvailable || streamState.isStreaming;
  // Set when quiet ended a recording the wake started: its transcript is sent once it is in the draft.
  const sendAfterWake = useRef(false);
  const wakeMic = useMemo(() => wakeRecorder({
    canStart: () => speechStateRef.current === 'idle' && !micDisabledRef.current,
    start: () => { void startRecording(); },
    stop: () => {
      void (async () => {
        try {
          const text = await stopRecording();
          acceptTranscript(text);
          sendAfterWake.current = !!text.trim();
        } catch {
          // Error is captured in useSpeech and shown by TranscriptPreview
        }
      })();
    },
  }), [startRecording, stopRecording, acceptTranscript]);
  const wake = useWake({ enabled: wakeEnabled, quietS: wakeQuietS, onWake: wakeMic.onWake, onQuiet: wakeMic.onQuiet });
  useEffect(() => {
    // One toast per error, however often the chat page remounts while it lasts.
    if (wake.status.state === 'error') toast.error(wake.status.detail, { id: 'wake-error' });
  }, [wake.status]);

  const handleMicClick = useCallback(async () => {
    if (speechState === 'recording') {
      wakeMic.ended();
      wake.release();
      await stopAndAccept();
    } else {
      await startRecording();
    }
  }, [speechState, startRecording, stopAndAccept, wakeMic, wake]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }, [input]);

  // One after another: the status line shows one read at a time, and a file
  // that fails is named in a toast without dropping the others.
  const attachFiles = useCallback(async (files: File[]) => {
    for (const file of files) {
      try {
        const pictures = attachmentsRef.current.filter((a) => a.kind === 'picture');
        if (
          classifyFile(file.name) === 'picture' &&
          pictures.length >= MAX_PICTURES &&
          !pictures.some((a) => a.name === file.name)
        ) {
          throw new Error(`At most ${MAX_PICTURES} pictures a message: ${file.name} was left out.`);
        }
        const read = await readAttachment(file, {
          extract: extractDocumentText,
          transcribe: (f) => transcribeAudio(f, f.name),
          shrink: shrinkPicture,
          onStatus: setAttachStatus,
        });
        attachmentsRef.current = addAttachment(attachmentsRef.current, read);
        setAttachments((list) => addAttachment(list, read));
      } catch (err) {
        toast.error(err instanceof Error ? err.message : String(err));
      }
    }
  }, []);

  const stopStreaming = useCallback(() => {
    abortRef.current?.abort();
    resetStream();
  }, [resetStream]);

  // `resent` is a regenerated or edited message: it goes as it is and leaves the draft alone.
  const api = useSource('api');
  const apiSeenOk = useRef(false);
  if (api.state === 'ok') apiSeenOk.current = true;
  const apiOffline = () => offlineKnown(apiSeenOk.current);
  const offlineNow = api.state === 'offline' && apiOffline();

  const sendMessage = useCallback(async (resent?: string, gesture = false, tool?: string) => {
    const content = resent ?? composeMessage(input, attachments);
    if (!content || streamState.isStreaming || (attachStatus && resent === undefined)) return;
    // offline, the model list never came: the message waits and gets a model when it is sent
    if (!selectedModel && !apiOffline()) {
      toast.error('Pick a model first (⌘K)');
      return;
    }
    // only a send the person just made, accepted by the checks above, may raise the browser prompt
    if (gesture) askWebNotifyPermission();
    const pictures =
      resent === undefined
        ? attachments.flatMap((a) => (a.kind === 'picture' && a.url ? [{ name: a.name, url: a.url }] : []))
        : takeCarried();

    if (resent === undefined) {
      setInput('');
      setAttachments([]);
    }

    // Deep Research reads text only: a picture goes to the chat, whose model sees it.
    const researching =
      !tool && deepResearch && !pictures.length && deepResearchFits(content, activeId ? useAppStore.getState().messages.length : 0);
    let convId = activeId;
    if (!convId) {
      convId = createConversation(selectedModel);
    }

    const userMsg: ChatMessage = {
      id: generateId(),
      role: 'user',
      content,
      // a resent message has none: the bubble reads them from its text
      ...(resent === undefined && attachments.length
        ? { attachmentNames: attachments.map((a) => a.name) }
        : resent !== undefined && pictures.length
          ? { attachmentNames: [...attachedNames(resent), ...pictures.map((p) => p.name)] }
          : {}),
      timestamp: Date.now(),
    };
    keepPictures(userMsg.id, pictures);
    addMessage(convId, userMsg);

    // Offline: keep it on the device; the flush effect sends it when the server answers.
    if (apiOffline()) {
      useAppStore.getState().markQueued(convId, userMsg.id);
      return;
    }

    // Build API messages before adding assistant placeholder
    const currentMessages = useAppStore.getState().messages;
    const apiMessages = withPictures(currentMessages);

    const assistantMsg: ChatMessage = {
      id: generateId(),
      role: 'assistant',
      content: '',
      timestamp: Date.now(),
      isResearch: researching || undefined,
      answering: true,
    };
    addMessage(convId, assistantMsg);

    const useTool = tool ?? (imageMode ? 'image_generate' : videoMode ? 'video_generate' : undefined);

    // Start streaming
    const startTime = Date.now();

    const controller = new AbortController();
    abortRef.current = controller;

    let accumulatedContent = '';
    let usage: TokenUsage | undefined;
    let complexity: { score: number; tier: string; suggested_max_tokens: number } | undefined;
    let audioMeta: { url: string } | undefined;
    let routedEngine: string | undefined;
    let modelName: string | undefined;
    const toolCalls: ToolCallInfo[] = [];
    const uiBlocks: A2uiNode[] = [];
    const researchTraces: ResearchSearchTrace[] = [];
    const researchSourcesByRef = new Map<number, ResearchSource>();
    const flushSources = () =>
      Array.from(researchSourcesByRef.values()).sort((a, b) => a.ref - b.ref);
    // The stream is over or starts over: what it left running never reports back.
    const settleTools = () =>
      settleToolCalls(toolCalls).forEach((tc) => useAppStore.getState().pushActivity({ source: 'tool', call: { ...tc } }));
    let lastFlush = 0;
    let ttftMs: number | undefined;

    setStreamState({
      conversationId: convId,
      isStreaming: true,
      phase: researching ? 'Researching...' : 'Generating...',
      activeToolCalls: [],
      content: '',
    });
    useAppStore.getState().addLogEntry({
      timestamp: Date.now(),
      level: 'info',
      category: 'chat',
      message: researching
        ? `Research: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}"`
        : `Request: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}" → ${selectedModel}`,
    });

    let answered = true;
    let stopped = false;
    let queued = false;
    const wait = waitNotice(review.lang);
    if (researching) void wait.start('research');
    // the server sent something back: it began the answer, so a cut here is an interruption, never an unsent message
    let heard = false;
    let interrupted = false;
    try {
      if (researching) {
        for await (const ev of streamResearch(
          content,
          selectedModel,
          controller.signal,
          apiMessages.find((m) => m.role === 'user')?.content,
        )) {
          heard = true;
          if (ev.type === 'search_call') {
            const trace: ResearchSearchTrace = {
              id: generateId(),
              query: ev.arguments?.query ?? '',
              person: ev.arguments?.person,
              timeRange: ev.arguments?.time_range,
              status: 'pending',
            };
            researchTraces.push(trace);
            setStreamState({ phase: `Searching: ${trace.query}` });
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'info',
              category: 'tool',
              message: `Search: "${trace.query}"${trace.person ? ` (person: ${trace.person})` : ''}`,
            });
          } else if (ev.type === 'step') {
            // A wait in line says the same step again and again: one row is enough.
            if (researchTraces[researchTraces.length - 1]?.query !== ev.text)
              researchTraces.push({ id: generateId(), query: ev.text, status: 'complete', step: true });
            setStreamState({ phase: ev.text });
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
          } else if (ev.type === 'search_result') {
            const pending = [...researchTraces].reverse().find((t) => t.status === 'pending');
            if (pending) {
              pending.status = 'complete';
              pending.numHits = ev.num_hits;
              pending.topTitles = ev.top_titles;
            }
            if (ev.sources) {
              for (const src of ev.sources) {
                if (src && typeof src.ref === 'number' && !researchSourcesByRef.has(src.ref)) {
                  researchSourcesByRef.set(src.ref, src);
                }
              }
            }
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
          } else if (ev.type === 'synthesis') {
            if (!ttftMs) ttftMs = Date.now() - startTime;
            accumulatedContent += ev.text;
            setStreamState({ content: accumulatedContent, phase: '' });
            const now = Date.now();
            if (now - lastFlush >= 80) {
              updateLastAssistant(
                convId,
                accumulatedContent,
                undefined,
                undefined,
                undefined,
                undefined,
                [...researchTraces],
                flushSources(),
              );
              lastFlush = now;
            }
          } else if (ev.type === 'system_metrics') {
            // Live GPU sample — feed straight to the System panel so Power
            // (W) and Energy (kJ) tick up in real time as the agent runs.
            useAppStore.getState().setLiveEnergy({
              power_w: ev.power_w,
              energy_j: ev.energy_j,
              duration_s: ev.duration_s,
            });
          } else if (ev.type === 'error') {
            // Backend setup/worker failure (Ollama down, planner model
            // missing, KnowledgeStore locked, etc.). Without surfacing the
            // message, the user sees only the generic "No response was
            // generated" fallback and has no way to self-diagnose.
            const msg = ev.message || 'Research failed (no detail provided)';
            accumulatedContent = accumulatedContent
              ? `${accumulatedContent}\n\n**Research stopped:** ${msg}`
              : `**Research failed:** ${msg}`;
            setStreamState({ content: accumulatedContent, phase: '' });
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'error',
              category: 'chat',
              message: `Deep Research error: ${msg}`,
            });
            toast.error(msg, { duration: 8000 });
          } else if (ev.type === 'done') {
            if (ev.usage) {
              usage = {
                prompt_tokens: ev.usage.prompt_tokens ?? 0,
                completion_tokens: ev.usage.completion_tokens ?? 0,
                total_tokens:
                  ev.usage.total_tokens ??
                  (ev.usage.prompt_tokens ?? 0) +
                    (ev.usage.completion_tokens ?? 0),
              };
              // Optimistically roll this research turn into the session
              // counters so the Session panel updates the moment the
              // stream finishes, regardless of how /v1/savings aggregates
              // research telemetry server-side.
              useAppStore.getState().incrementSavings(usage);
            }
            // Hold the final live numbers visible for a beat so the panel
            // doesn't flash to 0 between the SSE close and the next
            // /v1/telemetry/energy poll picking up the persisted record.
            window.setTimeout(() => {
              useAppStore.getState().setLiveEnergy(null);
            }, 1500);
            break;
          }
        }
      } else {
      for await (const sseEvent of streamChat(
        {
          model: selectedModel, messages: apiMessages, stream: true, temperature, max_tokens: maxTokens,
          ...(useTool ? { use_tool: useTool } : {}),
        },
        controller.signal,
      )) {
        heard = true;
        const eventName = sseEvent.event;

        const notice = readNotice(sseEvent);
        if (eventName === 'restart') {
          // The app was backgrounded mid-answer and the request is sent again:
          // the new answer starts over, so the cut one is dropped.
          accumulatedContent = '';
          settleTools();
          toolCalls.length = 0;
          uiBlocks.length = 0;
          setStreamState({ content: '', phase: 'Reconnecting...', activeToolCalls: [] });
          updateLastAssistant(convId, '', []);
        } else if (notice?.kind === 'error') {
          throw new Error(notice.message);
        } else if (notice) {
          setStreamState({ phase: notice.message, queue: notice.queue ?? null });
          if (notice.queue) void wait.start('turn');
        } else if (eventName === 'agent_turn_start') {
          setStreamState({ phase: 'Agent thinking...' });
        } else if (eventName === 'inference_start') {
          setStreamState({ phase: 'Generating...' });
          useAppStore.getState().addLogEntry({
            timestamp: Date.now(), level: 'info', category: 'chat',
            message: `Generating with ${selectedModel}...`,
          });
        } else if (eventName === 'tool_call_start') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc: ToolCallInfo = {
              id: generateId(),
              tool: data.tool,
              arguments: serializeToolCallArguments(data.arguments),
              status: 'running',
            };
            toolCalls.push(tc);
            const long = toolWait(data.tool);
            if (long) void wait.start(long);
            accumulatedContent = answerAfter(accumulatedContent, eventName);
            setStreamState({
              content: accumulatedContent,
              phase: `Calling ${data.tool}...`,
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
            useAppStore.getState().pushActivity({ source: 'tool', call: { ...tc } });
          } catch {}
        } else if (eventName === 'tool_call_progress') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc = toolCalls.find(
              (t) => t.tool === data.tool && t.status === 'running',
            );
            if (tc && typeof data.text === 'string') {
              if (tc.steps?.[tc.steps.length - 1] !== data.text) tc.steps = [...(tc.steps ?? []), data.text];
              setStreamState({ phase: data.text, activeToolCalls: [...toolCalls] });
              updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
            }
          } catch {}
        } else if (eventName === 'tool_call_end') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc = toolCalls.find(
              (t) => t.tool === data.tool && t.status === 'running',
            );
            if (tc) {
              tc.status = data.success ? 'success' : 'error';
              if (typeof data.latency === 'number') tc.latency = data.latency * 1000; // sent in seconds
              tc.result = data.result;
              if (typeof data.metadata?.image === 'string') tc.image = data.metadata.image;
              if (typeof data.metadata?.video === 'string') tc.video = data.metadata.video;
              if (typeof data.metadata?.document === 'string') {
                tc.document = data.metadata.document;
                tc.title = typeof data.metadata.title === 'string' ? data.metadata.title : '';
              }
              // The same id as the start: the row grows from arguments to result.
              useAppStore.getState().pushActivity({ source: 'tool', call: { ...tc } });
            }
            setStreamState({
              phase: 'Generating...',
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
          } catch {}
        } else if (eventName === 'ui') {
          // A generated block joins the turn as data; the renderer decides what it becomes.
          try {
            const data = JSON.parse(sseEvent.data);
            if (data?.name === 'a2ui.panel') {
              uiBlocks.push(data.value as A2uiNode);
              updateLastAssistant(
                convId,
                accumulatedContent,
                toolCalls.length > 0 ? [...toolCalls] : undefined,
                undefined,
                undefined,
                undefined,
                undefined,
                undefined,
                [...uiBlocks],
              );
            }
          } catch {}
        } else {
          try {
            const data = JSON.parse(sseEvent.data);
            // the door (or the engine, relaying its refusal) ends a chat with an error frame
            if (data.error) throw chatErrorFromBody(Number(data.error.status) || 0, data);
            const delta = data.choices?.[0]?.delta;
            if (data.usage) usage = data.usage;
            if (data.complexity) complexity = data.complexity;
            audioMeta = audioFromCompletionChunk(data) ?? audioMeta;
            routedEngine = engineFromCompletionChunk(data) ?? routedEngine;
            modelName = modelNameFromCompletionChunk(data) ?? modelName;
            if (delta?.content) {
              if (!ttftMs) ttftMs = Date.now() - startTime;
              accumulatedContent = answerAfter(accumulatedContent, eventName, delta.content);
              setStreamState({ content: accumulatedContent, phase: '' });

              const now = Date.now();
              if (now - lastFlush >= 80) {
                updateLastAssistant(
                  convId,
                  accumulatedContent,
                  toolCalls.length > 0 ? [...toolCalls] : undefined,
                );
                lastFlush = now;
              }
            }
            if (data.choices?.[0]?.finish_reason === 'stop') break;
          } catch (e) {
            if (e instanceof ChatError) throw e;
          }
        }
      }
      }
    } catch (err: any) {
      if (err.name === 'AbortError') {
        // User cancelled or model switch — keep whatever was accumulated
        stopped = true;
        if (!accumulatedContent) accumulatedContent = '(Generation stopped)';
      } else if (isOffline(err) && unreachableOutcome(heard, !!accumulatedContent || !!toolCalls.length || !!uiBlocks.length) === 'interrupt') {
        // the app's engine or the host went away mid-answer: the person runs it again, it is never re-sent on its own
        interrupted = true;
      } else if (isOffline(err) && !accumulatedContent && !toolCalls.length && !uiBlocks.length) {
        // nothing came back: the message waits, and the empty answer slot goes
        queued = true;
        useAppStore.getState().markQueued(convId, userMsg.id);
        useAppStore.getState().removeMessage(convId, assistantMsg.id);
        void registry.refresh('api');
      } else {
        const errMsg = err?.message || String(err);
        accumulatedContent =
          accumulatedContent || `Error: ${describeChatError(err)}`;
        useAppStore.getState().addLogEntry({
          timestamp: Date.now(), level: 'error', category: 'chat',
          message: `Stream error: ${errMsg}`,
        });
      }
      // If we tore out mid-research, make sure the live System panel
      // numbers don't get stuck on the last sample.
      useAppStore.getState().setLiveEnergy(null);
      answered = false;
    } finally {
      settleTools();
      if (queued) {
        wait.end('stopped', '');
        resetStream();
        abortRef.current = null;
        return;
      }
      if (!accumulatedContent && !interrupted) {
        answered = false;
        accumulatedContent = 'No response was generated. Please try again.';
      }
      const totalMs = Date.now() - startTime;
      const appState = useAppStore.getState();
      const selectedOwner = appState.models.find((m) => m.id === selectedModel)?.owned_by;
      const engineLabel = resolveChatEngine({
        routedEngine,
        serverEngine: appState.serverInfo?.engine,
        selectedModel,
        selectedOwner,
      });
      const telemetry: MessageTelemetry = {
        engine: engineLabel,
        model_id: selectedModel,
        // Deep Research streams carry no model: use the picker's name for it.
        model_name: modelName ?? modelDisplayName(appState.models, selectedModel),
        total_ms: totalMs,
        ttft_ms: ttftMs,
        tokens_per_sec: usage?.completion_tokens
          ? usage.completion_tokens / (totalMs / 1000)
          : undefined,
        complexity_score: complexity?.score,
        complexity_tier: complexity?.tier,
        suggested_max_tokens: complexity?.suggested_max_tokens,
      };
      // audioMeta comes from the completion itself, above: the server sets it
      // only when this run produced audio.

      updateLastAssistant(
        convId,
        accumulatedContent,
        toolCalls.length > 0 ? toolCalls : undefined,
        usage,
        telemetry,
        audioMeta,
        researchTraces.length > 0 ? researchTraces : undefined,
        researchSourcesByRef.size > 0 ? flushSources() : undefined,
        uiBlocks.length > 0 ? uiBlocks : undefined,
      );
      if (interrupted) useAppStore.getState().markInterrupted(convId, assistantMsg.id);
      resetStream();
      useAppStore.getState().addLogEntry({
        timestamp: Date.now(), level: 'info', category: 'chat',
        message: `Response: ${accumulatedContent.length} chars`,
      });
      abortRef.current = null;
      const waited = wait.end(stopped ? 'stopped' : answered ? 'ready' : 'failed', accumulatedContent);
      if (answered && !waited) {
        void notifyAnswerReady(accumulatedContent);
      }

      // Research path updates session counters optimistically from the
      // `done` event's usage payload — re-fetching here would overwrite
      // it with a potentially stale snapshot if the server's research
      // telemetry hasn't been merged into /v1/savings yet.
      if (!researching) {
        fetchSavings()
          .then((data) => useAppStore.getState().setSavings(data))
          .catch(() => {});
      }
    }
  }, [
    input,
    attachments,
    attachStatus,
    activeId,
    selectedModel,
    streamState.isStreaming,
    createConversation,
    addMessage,
    updateLastAssistant,
    setStreamState,
    resetStream,
    deepResearch,
    imageMode,
    videoMode,
    temperature,
    maxTokens,
    review.lang,
  ]);

  // One flush per conversation per time the server came back, so a send that fails again does not loop.
  const flushedFor = useRef('');
  useEffect(() => {
    const key = `${activeId}:${api.since}`;
    // taken only when sendMessage will send it: it refuses with no model, and the model list loads after health
    if (api.state !== 'ok' || !activeId || !selectedModel || modelLoading || streamState.isStreaming || flushedFor.current === key) return;
    flushedFor.current = key;
    carryPictures(useAppStore.getState().messages.filter((m) => m.queued).map((m) => m.id));
    const queued = useAppStore.getState().takeQueued(activeId);
    if (queued !== null) void sendMessage(queued);
  }, [api.state, api.since, activeId, selectedModel, modelLoading, streamState.isStreaming, sendMessage]);

  const resend = useAppStore((s) => s.resend);
  useEffect(() => {
    if (!resend || streamState.isStreaming) return;
    const store = useAppStore.getState();
    if (resend.conversationId !== activeId) return store.dropResend();
    // Taken, which cuts the chat, only when sendMessage will send it: just after a launch the model
    // list is still loading, so it waits; with no model at all the chat stays as it was.
    if (!selectedModel && !apiOffline()) {
      if (modelsLoading) return;
      store.dropResend();
      toast.error('Pick a model first (⌘K)');
      return;
    }
    const taken = store.takeResend();
    if (taken) void sendMessage(taken.content, false, taken.tool);
  }, [resend, streamState.isStreaming, activeId, selectedModel, modelsLoading, api.state, sendMessage]);

  // "hey jarvis", the request, then quiet: sent with no press, as the cockpit's Talk does.
  useEffect(() => {
    if (!sendAfterWake.current || !input) return;
    sendAfterWake.current = false;
    void sendMessage();
  }, [input, sendMessage]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (sendsOnEnter(e)) {
      e.preventDefault();
      sendMessage(undefined, true);
    }
  };

  return (
    <div
      className="px-4 pb-4 pt-2"
      style={{ maxWidth: 'var(--chat-max-width)', margin: '0 auto', width: '100%' }}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return;
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        if (streamState.isStreaming) return;
        void attachFiles(Array.from(e.dataTransfer.files));
      }}
    >
      {offlineNow && (
        <p role="status" className="mb-2 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
          {getGuestMode() ? waitingOwnerNote(savedLang(), review.owner) : OFFLINE_NOTE[savedLang()]}
        </p>
      )}
      <div className="mb-2 flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDeepResearch(!deepResearch)}
            disabled={streamState.isStreaming || messages.length > 0}
            aria-pressed={researchShown}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
            style={chipStyle(researchShown)}
            title={
              messages.length > 0
                ? 'Deep Research reads only your question: start a new conversation to use it'
                : deepResearch ? 'Deep Research: on' : 'Deep Research: off'
            }
          >
            <Search size={12} />
            Deep Research
          </button>
          <button
            type="button"
            onClick={() => setImageMode(!imageMode)}
            disabled={streamState.isStreaming}
            aria-pressed={imageMode}
            data-image-mode
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
            style={chipStyle(imageMode)}
            title={imageMode ? 'Image: on, each message makes a picture' : 'Image: off'}
          >
            <ImageIcon size={12} />
            Image
          </button>
          {(videoShown || videoMode) && (
            <button
              type="button"
              onClick={() => setVideoMode(!videoMode)}
              disabled={streamState.isStreaming}
              aria-pressed={videoMode}
              data-video-mode
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
              style={chipStyle(videoMode)}
              title={videoMode ? 'Video: on, each message makes a short video' : 'Video: off'}
            >
              <VideoIcon size={12} />
              Video
            </button>
          )}
        </div>
        {deepResearch && corpusSync.syncing && corpusSync.itemsSynced > 0 && (
          <div
            className="text-[11px] leading-snug"
            style={{ color: 'var(--color-text-tertiary)' }}
          >
            Searching over{' '}
            <span key={corpusSync.itemsSynced} className="sync-bump" style={{ color: 'var(--color-text-secondary)' }}>
              {corpusSync.itemsSynced.toLocaleString()}
            </span>{' '}
            items — sync in progress, results will improve as more data is indexed.
          </div>
        )}
      </div>
      {/* Absent speech backend: no strip at all — the mic tooltip already says so. */}
      {speechEnabled && speechSource.state !== 'absent' && (
        <TranscriptPreview
          state={speechState}
          elapsedMs={speechElapsedMs}
          level={speechLevel}
          interim={speechInterim}
          error={speechError}
          source={speechSource}
          onDismiss={clearSpeechError}
        />
      )}
      <AttachStatus status={attachStatus} />
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {attachments.map((a) => (
            <AttachmentChip
              key={a.name}
              attachment={a}
              onRemove={() => setAttachments((list) => removeAttachment(list, a.name))}
            />
          ))}
        </div>
      )}
      <BusyLine door={review.door} model={selectedModel ?? ''} active={!streamState.isStreaming} owner={review.owner} lang={review.lang} />
      <div
        className="flex items-center gap-2 rounded-2xl px-4 py-3 transition-shadow"
        style={{
          background: 'var(--color-input-bg)',
          border: `1px solid ${dragOver ? 'var(--color-accent)' : 'var(--color-input-border)'}`,
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={selectedModel || offlineNow ? 'Message Pronis...' : 'Pick a model first (⌘K)...'}
          rows={1}
          className="flex-1 bg-transparent outline-none resize-none text-sm leading-relaxed"
          style={{ color: 'var(--color-text)', maxHeight: '200px' }}
          disabled={streamState.isStreaming || modelLoading}
        />
        {isCurrentChatStreaming ? (
          <button
            onClick={stopStreaming}
            className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer"
            style={{ background: 'var(--color-error)', color: 'var(--color-on-accent)' }}
            title="Stop generating"
          >
            <Square size={16} />
          </button>
        ) : (
          <div className="flex items-center gap-1">
            <input
              ref={fileInputRef}
              type="file"
              accept={ATTACH_ACCEPT}
              multiple
              className="hidden"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = '';
                void attachFiles(files);
              }}
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={streamState.isStreaming || !!attachStatus}
              title="Attach a document or a recording"
              aria-label="Attach a document or a recording"
              className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer disabled:opacity-30 disabled:cursor-default"
              style={{ color: 'var(--color-text-tertiary)' }}
            >
              <Paperclip size={16} />
            </button>
            <MicButton
              state={speechState}
              onClick={handleMicClick}
              disabled={micDisabled}
              reason={micReason}
            />
            <button
              onClick={() => sendMessage(undefined, true)}
              disabled={streamState.isStreaming || (!input.trim() && !attachments.length) || !!attachStatus || modelLoading || (!selectedModel && !offlineNow)}
              title={selectedModel || offlineNow ? 'Send message' : 'Pick a model first (⌘K)'}
              className={SEND_BUTTON_CLASS}
              style={{
                background: input.trim() || attachments.length ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                color: input.trim() || attachments.length ? 'white' : 'var(--color-text-tertiary)',
              }}
            >
              <Send size={16} className="block" />
            </button>
          </div>
        )}
      </div>
      <PasteHint show={exceedsPasteLimit(input, pasteLimitTokens)} />
      <div className="flex items-center justify-center mt-2 text-[11px] max-md:hidden" style={{ color: 'var(--color-text-tertiary)' }}>
        <span>
          <kbd className="font-mono">Enter</kbd> to send &middot;{' '}
          <kbd className="font-mono">Shift+Enter</kbd> for new line
        </span>
      </div>
    </div>
  );
}

// The composer's mode chips: accent when on, an outline when off.
function chipStyle(on: boolean): React.CSSProperties {
  return {
    background: on ? 'var(--color-accent-subtle)' : 'transparent',
    border: `1px solid ${on ? 'var(--color-accent)' : 'var(--color-border)'}`,
    color: on ? 'var(--color-accent)' : 'var(--color-text-tertiary)',
  };
}
