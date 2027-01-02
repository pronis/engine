import { create } from 'zustand';
import { carryPictures, loadPictures } from './pictures';
import { videoAvailable, type Media } from './media';
import type {
  A2uiNode,
  Conversation,
  ChatMessage,
  LiveEnergyMetrics,
  LogEntry,
  ModelInfo,
  MessageTelemetry,
  ResearchSearchTrace,
  ResearchSource,
  SavingsData,
  ServerInfo,
  StreamState,
  ToolCallInfo,
  TokenUsage,
} from '../types';
import type { ManagedAgent, PendingApproval } from './api';
import { appendActivity, toActivityRow } from './activity';
import type { ActivityInput, ActivityRow } from './activity';
import { isEmbedOnlyModel } from './model-capabilities';
import { guestNoticeHidden, getGuestMode, ownerGuestView, panelStartsOpen } from './guest';
import { appendNotification, NOTIFICATIONS_CAP, toNotification, unreadCount } from './notifications';
import type { Notification, NotificationInput } from './notifications';
import type { OAuthSetupInfo } from '../types/connectors';
import { serializeToolCallArguments } from './tool-call';

export interface CachedConnector {
  connector_id: string;
  display_name: string;
  connected: boolean;
  chunks: number;
  auth_type: string;
  oauth_setup?: OAuthSetupInfo | null;
}

// ── localStorage persistence ──────────────────────────────────────────

const CONVERSATIONS_KEY = 'openjarvis-conversations';
const SETTINGS_KEY = 'openjarvis-settings';
const OPTIN_KEY = 'openjarvis-optin';
const OPTIN_NAME_KEY = 'openjarvis-display-name';
const OPTIN_EMAIL_KEY = 'openjarvis-email';
const OPTIN_ANONID_KEY = 'openjarvis-anon-id';
const OPTIN_SEEN_KEY = 'openjarvis-optin-seen';
const DOCK_KEY = 'openjarvis-dock';

export type DockTab = 'now' | 'approvals' | 'system';

export interface ApprovalDecision {
  action: PendingApproval;
  decision: 'approved' | 'denied';
  decidedAt: number;
}

function loadDock(): { open: boolean; tab: DockTab } {
  try {
    const raw = localStorage.getItem(DOCK_KEY);
    if (raw) return { open: true, tab: 'now', ...JSON.parse(raw) };
  } catch {
    // fall through to the default
  }
  return { open: true, tab: 'now' };
}

function saveDock(open: boolean, tab: DockTab): void {
  localStorage.setItem(DOCK_KEY, JSON.stringify({ open, tab }));
}

interface ConversationStore {
  version: 1;
  conversations: Record<string, Conversation>;
  activeId: string | null;
}

function generateId(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

// Streamed text lands in memory at once and reaches localStorage at most every
// FLUSH_MS: writing the whole store on every chunk kept phones hot (2026-12-24).
const FLUSH_MS = 500;
type PendingAnswer = { conversationId: string; patch: Partial<ChatMessage>; updatedAt: number };
let pendingAnswer: PendingAnswer | null = null;
let pendingTimer: ReturnType<typeof setTimeout> | null = null;

export function flushPendingAnswer(): void {
  if (pendingTimer) clearTimeout(pendingTimer);
  pendingTimer = null;
  const pending = pendingAnswer;
  pendingAnswer = null;
  if (!pending) return;
  const store = readConversations();
  const conv = store.conversations[pending.conversationId];
  const last = conv?.messages[conv.messages.length - 1];
  if (!conv || last?.role !== 'assistant') return;
  Object.assign(last, pending.patch);
  conv.updatedAt = pending.updatedAt;
  saveConversations(store);
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('pagehide', flushPendingAnswer);
  window.addEventListener('beforeunload', flushPendingAnswer);
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flushPendingAnswer();
  });
}

// Every read sees the latest streamed text, so no action saves over it.
function loadConversations(): ConversationStore {
  flushPendingAnswer();
  return readConversations();
}

function readConversations(): ConversationStore {
  try {
    const raw = localStorage.getItem(CONVERSATIONS_KEY);
    if (!raw) return { version: 1, conversations: {}, activeId: null };
    const parsed = JSON.parse(raw);
    if (parsed.version === 1) {
      let repaired = false;
      for (const conversation of Object.values(parsed.conversations ?? {}) as Conversation[]) {
        for (const message of conversation.messages ?? []) {
          for (const toolCall of message.toolCalls ?? []) {
            const argumentsText = serializeToolCallArguments(toolCall.arguments);
            if (argumentsText !== toolCall.arguments) {
              toolCall.arguments = argumentsText;
              repaired = true;
            }
          }
        }
      }
      if (repaired) {
        try {
          localStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(parsed));
        } catch {
          // Keep the repaired conversations usable in memory when storage is
          // read-only or full. A failed best-effort writeback must not make
          // otherwise readable conversation history disappear from the UI.
        }
      }
      return parsed;
    }
    return { version: 1, conversations: {}, activeId: null };
  } catch {
    return { version: 1, conversations: {}, activeId: null };
  }
}

function saveConversations(store: ConversationStore): void {
  localStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(store));
}

export type ThemeMode = 'light' | 'dark' | 'system';

interface Settings {
  theme: ThemeMode;
  apiUrl: string;
  // Local server API key (OPENJARVIS_API_KEY). Sent as a Bearer token on
  // /v1 + /api requests so a key-protected `jarvis serve` doesn't 401 the
  // frontend (#266). Empty = no auth header (keyless local default).
  apiKey: string;
  fontSize: 'small' | 'default' | 'large';
  defaultModel: string;
  // The model Pronis opened this page on (`?model=`, url-token.ts): kept in the list even when
  // the engine's own list leaves it out, as it does another box's model.
  handedModel?: string;
  defaultAgent: string;
  temperature: number;
  maxTokens: number;
  // Pasted text past this many tokens gets a hint that it is read in sections.
  pasteLimitTokens: number;
  speechEnabled: boolean;
  // "hey jarvis" presses the mic button; per device, off until chosen.
  wakeEnabled: boolean;
  wakeQuietS: number;
  /** the phone's assistant panel reads its answers aloud */
  assistSpeak: boolean;
  /** seconds of quiet that end a question asked to the assistant panel */
  assistQuietS: number;
  voiceOutputEnabled: boolean;
  voiceAutoplay: boolean;
  // Set once the mic-on default has been applied to a saved settings blob.
  speechDefaultOn?: boolean;
  // Guest mode hides Agents, Cockpit and Get Started unless this is on.
  showAdvancedPages: boolean;
  // IANA time zone for dates in answers; '' = this device's zone.
  timeZone: string;
}

function loadSettings(): Settings {
  const defaults: Settings = {
    theme: 'system',
    apiUrl: '',
    apiKey: '',
    fontSize: 'default',
    defaultModel: '',
    defaultAgent: '',
    temperature: 0.7,
    maxTokens: 4096,
    pasteLimitTokens: 6000,
    speechEnabled: true,
    speechDefaultOn: true,
    wakeEnabled: false,
    wakeQuietS: 4,
    assistSpeak: true,
    assistQuietS: 1.5,
    voiceOutputEnabled: false,
    voiceAutoplay: false,
    showAdvancedPages: ownerGuestView(import.meta.env),
    timeZone: '',
  };
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return defaults;
    const saved = JSON.parse(raw);
    // Every save wrote the old `speechEnabled: false` default, so a saved false is not a choice:
    // the mic turns on once, and a later switch-off sticks.
    if (!saved.speechDefaultOn) Object.assign(saved, { speechEnabled: true, speechDefaultOn: true });
    return { ...defaults, ...saved };
  } catch {
    return defaults;
  }
}

function saveSettings(settings: Settings): void {
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
}

// ── Store ─────────────────────────────────────────────────────────────

const INITIAL_STREAM: StreamState = {
  conversationId: null,
  isStreaming: false,
  phase: '',
  activeToolCalls: [],
  content: '',
  queue: null,
};

interface AppState {
  // Conversations
  conversations: Conversation[];
  activeId: string | null;
  messages: ChatMessage[];
  streamState: StreamState;

  // Models & server
  models: ModelInfo[];
  modelsLoading: boolean;
  selectedModel: string;
  serverInfo: ServerInfo | null;
  savings: SavingsData | null;

  // Settings
  settings: Settings;

  // Command palette
  commandPaletteOpen: boolean;

  // Sidebar
  sidebarOpen: boolean;

  // Dock — the right-hand panel; `systemPanelOpen` is its open/collapsed state
  systemPanelOpen: boolean;
  dockTab: DockTab;
  /** Approve/deny outcomes from this session, newest first — the cockpit's history. */
  approvalHistory: ApprovalDecision[];

  // Opt-in sharing
  optInEnabled: boolean;
  optInDisplayName: string;
  optInEmail: string;
  optInAnonId: string;
  optInModalSeen: boolean;
  optInModalOpen: boolean;

  // Actions: conversations
  loadConversations: () => void;
  importOverlayConversation: () => Promise<void>;
  /** read chats and settings again: the assistant panel writes both while the app is open */
  readStorage: () => void;
  createConversation: (model?: string) => string;
  selectConversation: (id: string) => void;
  deleteConversation: (id: string) => void;
  loadMessages: (conversationId: string | null) => void;
  addMessage: (conversationId: string, message: ChatMessage) => void;
  /** changes one message, wherever it stands by now; a chat deleted meanwhile stays deleted */
  updateMessage: (conversationId: string, messageId: string, patch: Partial<ChatMessage>) => void;
  updateLastAssistant: (
    conversationId: string,
    content: string,
    toolCalls?: ToolCallInfo[],
    usage?: TokenUsage,
    telemetry?: MessageTelemetry,
    audio?: { url: string },
    researchTraces?: ResearchSearchTrace[],
    researchSources?: ResearchSource[],
    uiBlocks?: A2uiNode[],
  ) => void;
  setStreamState: (state: Partial<StreamState>) => void;
  resetStream: () => void;

  // Deep Research toggle
  deepResearch: boolean;
  setDeepResearch: (on: boolean) => void;
  // Each message asks for a picture (the engine's image_generate tool).
  imageMode: boolean;
  setImageMode: (on: boolean) => void;
  videoMode: boolean;
  setVideoMode: (on: boolean) => void;
  /** the door's media block: the picture and video models and who may use them */
  media: Media | null;
  setMedia: (media: Media | null) => void;

  // Composer draft — store-backed so a finished transcription can land in it
  // as editable text without anything sending it
  composerDraft: string;
  setComposerDraft: (text: string | ((prev: string) => string)) => void;
  acceptTranscript: (text: string) => void;

  // Regenerate and edit: the composer sends `content` in place of a user message
  // and everything after it, which stay until `takeResend` says it is going out
  resend: Resend | null;
  resendFrom: (conversationId: string, messageId: string, content: string) => void;
  dropResend: () => void;
  takeResend: () => Resend | null;
  markInterrupted: (conversationId: string, messageId: string) => void;
  markQueued: (conversationId: string, messageId: string) => void;
  removeMessage: (conversationId: string, messageId: string) => void;
  takeQueued: (conversationId: string) => string | null;

  // Actions: models & server
  setModels: (models: ModelInfo[]) => void;
  setModelsLoading: (loading: boolean) => void;
  setSelectedModel: (model: string) => void;
  setServerInfo: (info: ServerInfo | null) => void;
  setSavings: (data: SavingsData | null) => void;
  incrementSavings: (usage: TokenUsage) => void;

  // Live GPU metrics — streamed from /api/research system_metrics events.
  // When non-null, the System panel renders this instead of polled values
  // so Power (W) and Energy (kJ) update in real time during a research run.
  liveEnergy: LiveEnergyMetrics | null;
  setLiveEnergy: (data: LiveEnergyMetrics | null) => void;

  // Actions: settings
  updateSettings: (partial: Partial<Settings>) => void;

  // Actions: UI
  setCommandPaletteOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  toggleSystemPanel: () => void;
  setSystemPanelOpen: (open: boolean) => void;
  setDockTab: (tab: DockTab) => void;
  openDock: (tab: DockTab) => void;
  recordApprovalDecision: (action: PendingApproval, decision: ApprovalDecision['decision']) => void;

  // Data sources (cached between visits to avoid empty-state flicker)
  cachedConnectors: CachedConnector[] | null;
  setCachedConnectors: (list: CachedConnector[] | null) => void;

  // Agents
  managedAgents: ManagedAgent[];
  managedAgentsLoading: boolean;
  selectedAgentId: string | null;

  // Actions: agents
  setManagedAgents: (agents: ManagedAgent[]) => void;
  setManagedAgentsLoading: (loading: boolean) => void;
  setSelectedAgentId: (id: string | null) => void;

  // Actions: opt-in sharing
  setOptIn: (enabled: boolean, displayName: string, email: string) => void;
  setOptInModalOpen: (open: boolean) => void;
  markOptInModalSeen: () => void;

  // Activity — one ring buffer for agent frames, chat tool calls and log lines
  activity: ActivityRow[];
  /** Normalizes and appends, or amends the row that already carries the id. */
  pushActivity: (input: ActivityInput) => void;
  addLogEntry: (entry: LogEntry) => void;
  clearActivity: () => void;

  // Notifications — newest first, one per id, capped; `unreadCount` follows the read flags
  notifications: Notification[];
  unreadCount: number;
  pushNotification: (input: NotificationInput) => void;
  /** one id, or every notification when called without one */
  markRead: (id?: string) => void;
  /** ids closed by hand; the same input never comes back */
  dismissedNotifications: string[];
  dismissNotification: (id: string) => void;

  // Model loading
  modelLoading: boolean;
  setModelLoading: (loading: boolean) => void;
}

interface Resend {
  conversationId: string;
  messageId: string;
  content: string;
  /** the picture or video tool the question was answered with: asked again, it makes one again */
  tool?: string;
}

const dock = loadDock();

/** A tool call still `running` when its answer ended never will finish: marked failed, returned. */
export function settleToolCalls(calls: ToolCallInfo[] | undefined): ToolCallInfo[] {
  const cut = (calls ?? []).filter((t) => t.status === 'running');
  for (const t of cut) t.status = 'error';
  return cut;
}

/**
 * An answer slot still marked `answering` when the app starts belongs to a run the last session
 * never finished (the app closed, taking its own engine along). It is marked interrupted for the
 * person to run again; never queued, so nothing is sent without them.
 */
export function markAnsweringInterrupted(): void {
  const store = loadConversations();
  let changed = false;
  for (const conv of Object.values(store.conversations)) {
    for (const m of conv.messages) {
      if (settleToolCalls(m.toolCalls).length) changed = true;
      if (!m.answering) continue;
      delete m.answering;
      m.interrupted = true;
      changed = true;
    }
  }
  if (changed) saveConversations(store);
}
// The assistant panel is a second page on the same storage (assist/main.tsx), opened while the app
// may be writing an answer: only the app's own start means its last run was cut off.
if (typeof window === 'undefined' || !window.location?.pathname.startsWith('/assist')) markAnsweringInterrupted();

export const useAppStore = create<AppState>((set, get) => {
  const initial = loadConversations();
  void loadPictures(
    new Set(
      Object.values(initial.conversations).flatMap((c) =>
        (c.messages ?? []).flatMap((m) => [m.id, ...(m.toolCalls ?? []).flatMap((t) => (t.image ? [t.image] : []))]),
      ),
    ),
  );
  const convList = Object.values(initial.conversations).sort(
    (a, b) => b.updatedAt - a.updatedAt,
  );

  return {
    conversations: convList,
    activeId: initial.activeId,
    messages:
      initial.activeId && initial.conversations[initial.activeId]
        ? initial.conversations[initial.activeId].messages
        : [],
    streamState: INITIAL_STREAM,

    models: [],
    modelsLoading: true,
    selectedModel: '',
    serverInfo: null,
    savings: null,

    settings: loadSettings(),

    commandPaletteOpen: false,
    sidebarOpen: panelStartsOpen(typeof window === 'undefined' ? Infinity : window.innerWidth),
    systemPanelOpen: panelStartsOpen(typeof window === 'undefined' ? Infinity : window.innerWidth, dock.open),
    dockTab: dock.tab,
    approvalHistory: [],

    optInEnabled: localStorage.getItem(OPTIN_KEY) === 'true',
    optInDisplayName: localStorage.getItem(OPTIN_NAME_KEY) || '',
    optInEmail: localStorage.getItem(OPTIN_EMAIL_KEY) || '',
    optInAnonId: localStorage.getItem(OPTIN_ANONID_KEY) || crypto.randomUUID(),
    optInModalSeen: localStorage.getItem(OPTIN_SEEN_KEY) === 'true',
    optInModalOpen: false,

    // ── Conversations ───────────────────────────────────────────────

    loadConversations: () => {
      const store = loadConversations();
      set({
        conversations: Object.values(store.conversations).sort(
          (a, b) => b.updatedAt - a.updatedAt,
        ),
        activeId: store.activeId,
      });
    },

    importOverlayConversation: async () => {
      try {
        const { invoke } = await import('@tauri-apps/api/core');
        const raw = await invoke<string>('get_overlay_conversation');
        if (!raw || raw === '[]') return;
        const overlay = JSON.parse(raw);
        if (!overlay.id || !overlay.messages?.length) return;
        const store = loadConversations();
        const existing = store.conversations[overlay.id];
        // Only update if the overlay has newer/more messages
        if (existing && existing.messages.length >= overlay.messages.length) return;
        // Track first use of overlay for this conversation
        if (!existing) {
          import('../lib/analytics').then(({ track }) => {
            track('feature_used', { feature_name: 'overlay' });
          });
        }
        store.conversations[overlay.id] = {
          id: overlay.id,
          title: overlay.title || 'Overlay chat',
          createdAt: overlay.createdAt || Date.now(),
          updatedAt: overlay.updatedAt || Date.now(),
          model: overlay.model || 'default',
          messages: overlay.messages,
        };
        saveConversations(store);
        set({
          conversations: Object.values(store.conversations).sort(
            (a, b) => b.updatedAt - a.updatedAt,
          ),
        });
      } catch {
        // Overlay command unavailable (non-Tauri or no overlay data)
      }
    },

    readStorage: () => {
      const chats = loadConversations().conversations;
      const conversations = Object.values(chats).sort((a, b) => b.updatedAt - a.updatedAt);
      set((s) => ({ conversations, settings: loadSettings(), messages: (s.activeId && chats[s.activeId]?.messages) || s.messages }));
    },

    createConversation: (model?: string) => {
      const store = loadConversations();
      const conv: Conversation = {
        id: generateId(),
        title: 'New chat',
        createdAt: Date.now(),
        updatedAt: Date.now(),
        model: model || get().selectedModel || 'default',
        messages: [],
      };
      store.conversations[conv.id] = conv;
      store.activeId = conv.id;
      saveConversations(store);
      set({
        conversations: Object.values(store.conversations).sort(
          (a, b) => b.updatedAt - a.updatedAt,
        ),
        activeId: conv.id,
        messages: [],
      });
      return conv.id;
    },

    selectConversation: (id: string) => {
      const store = loadConversations();
      store.activeId = id;
      saveConversations(store);
      const conv = store.conversations[id];
      set({
        activeId: id,
        messages: conv ? conv.messages : [],
      });
    },

    deleteConversation: (id: string) => {
      const streamState = get().streamState;
      if (streamState.isStreaming && streamState.conversationId === id) return;

      const store = loadConversations();
      delete store.conversations[id];
      if (store.activeId === id) {
        const remaining = Object.keys(store.conversations);
        store.activeId = remaining.length > 0 ? remaining[0] : null;
      }
      saveConversations(store);
      const convList = Object.values(store.conversations).sort(
        (a, b) => b.updatedAt - a.updatedAt,
      );
      const activeConv = store.activeId
        ? store.conversations[store.activeId]
        : null;
      set({
        conversations: convList,
        activeId: store.activeId,
        messages: activeConv ? activeConv.messages : [],
      });
    },

    loadMessages: (conversationId: string | null) => {
      if (!conversationId) {
        set({ messages: [] });
        return;
      }
      const store = loadConversations();
      const conv = store.conversations[conversationId];
      set({ messages: conv ? conv.messages : [] });
    },

    addMessage: (conversationId: string, message: ChatMessage) => {
      const store = loadConversations();
      const conv = store.conversations[conversationId];
      if (!conv) return;
      conv.messages.push(message);
      conv.updatedAt = Date.now();
      if (message.role === 'user' && conv.title === 'New chat') {
        conv.title =
          message.content.slice(0, 50) +
          (message.content.length > 50 ? '...' : '');
      }
      saveConversations(store);
      const conversations = Object.values(store.conversations).sort(
        (a, b) => b.updatedAt - a.updatedAt,
      );
      if (get().activeId === conversationId) {
        set({ messages: [...conv.messages], conversations });
      } else {
        set({ conversations });
      }
    },

    updateMessage: (conversationId, messageId, patch) => {
      const store = loadConversations();
      const conv = store.conversations[conversationId];
      const message = conv?.messages.find((m) => m.id === messageId);
      if (!conv || !message) return;
      Object.assign(message, patch);
      conv.updatedAt = Date.now();
      saveConversations(store);
      get().readStorage();
    },

    updateLastAssistant: (
      conversationId: string,
      content: string,
      toolCalls?: ToolCallInfo[],
      usage?: TokenUsage,
      telemetry?: MessageTelemetry,
      audio?: { url: string },
      researchTraces?: ResearchSearchTrace[],
      researchSources?: ResearchSource[],
      uiBlocks?: A2uiNode[],
    ) => {
      const patch: Partial<ChatMessage> = { content };
      if (toolCalls) patch.toolCalls = toolCalls;
      if (usage) patch.usage = usage;
      // telemetry comes with the last update only: the answer is no longer in progress
      if (telemetry) Object.assign(patch, { telemetry, answering: undefined });
      if (audio) patch.audio = audio;
      if (researchTraces) patch.researchTraces = researchTraces;
      if (researchSources) patch.researchSources = researchSources;
      if (uiBlocks) patch.uiBlocks = uiBlocks;
      if (pendingAnswer && pendingAnswer.conversationId !== conversationId) flushPendingAnswer();
      pendingAnswer = {
        conversationId,
        patch: { ...pendingAnswer?.patch, ...patch },
        updatedAt: Date.now(),
      };
      // The finished answer is written at once; only text still streaming waits.
      if (telemetry) flushPendingAnswer();
      else pendingTimer ??= setTimeout(flushPendingAnswer, FLUSH_MS);
      const messages = get().messages;
      const last = messages[messages.length - 1];
      if (get().activeId === conversationId && last?.role === 'assistant') {
        set({ messages: [...messages.slice(0, -1), { ...last, ...patch }] });
      }
    },

    setStreamState: (partial: Partial<StreamState>) => {
      // A new phase ends the wait in line unless the same update carries the line itself.
      const queue = 'queue' in partial || !('phase' in partial) ? {} : { queue: null };
      set((s) => ({ streamState: { ...s.streamState, ...partial, ...queue } }));
    },

    resetStream: () => {
      set({ streamState: INITIAL_STREAM });
    },

    // ── Deep Research ─────────────────────────────────────────────
    deepResearch: false,
    // One mode at a time: Deep Research answers in text, Image in a picture.
    setDeepResearch: (on: boolean) => set(on ? { deepResearch: true, imageMode: false, videoMode: false } : { deepResearch: false }),
    imageMode: false,
    setImageMode: (on: boolean) => set(on ? { imageMode: true, deepResearch: false, videoMode: false } : { imageMode: false }),
    videoMode: false,
    setVideoMode: (on: boolean) => set(on ? { videoMode: true, imageMode: false, deepResearch: false } : { videoMode: false }),
    media: null,
    setMedia: (media: Media | null) =>
      // A Video mode that outlives the model would send messages the door refuses.
      set(videoAvailable(media) ? { media } : { media, videoMode: false }),

    // ── Composer draft ────────────────────────────────────────────
    composerDraft: '',
    setComposerDraft: (text) =>
      set((s) => ({ composerDraft: typeof text === 'function' ? text(s.composerDraft) : text })),
    acceptTranscript: (text) => {
      const t = text.trim();
      if (!t) return;
      set((s) => ({ composerDraft: s.composerDraft ? `${s.composerDraft} ${t}` : t }));
    },

    // ── Regenerate / edit ─────────────────────────────────────────
    resend: null,
    resendFrom: (conversationId, messageId, content) => {
      const messages = loadConversations().conversations[conversationId]?.messages ?? [];
      const at = messages.findIndex((m) => m.id === messageId);
      if (at < 0 || !content.trim()) return;
      const answer = messages[at + 1];
      const tool =
        content === messages[at].content && answer?.role === 'assistant'
          ? answer.toolCalls?.find((t) => t.tool === 'image_generate' || t.tool === 'video_generate')?.tool
          : undefined;
      set({ resend: { conversationId, messageId, content, tool } });
    },
    dropResend: () => set({ resend: null }),
    takeResend: () => {
      const { resend } = get();
      if (!resend) return null;
      set({ resend: null });
      const store = loadConversations();
      const conv = store.conversations[resend.conversationId];
      const at = conv ? conv.messages.findIndex((m) => m.id === resend.messageId) : -1;
      if (!conv || at < 0) return null;
      carryPictures([resend.messageId]);
      conv.messages = conv.messages.slice(0, at);
      conv.updatedAt = Date.now();
      saveConversations(store);
      if (get().activeId === resend.conversationId) set({ messages: [...conv.messages] });
      return resend;
    },

    markInterrupted: (conversationId, messageId) => {
      const store = loadConversations();
      const msg = store.conversations[conversationId]?.messages.find((m) => m.id === messageId);
      if (!msg) return;
      msg.interrupted = true;
      delete msg.answering;
      saveConversations(store);
      if (get().activeId === conversationId) set({ messages: [...store.conversations[conversationId].messages] });
    },
    markQueued: (conversationId, messageId) => {
      const store = loadConversations();
      const msg = store.conversations[conversationId]?.messages.find((m) => m.id === messageId);
      if (!msg) return;
      msg.queued = true;
      saveConversations(store);
      if (get().activeId === conversationId) set({ messages: [...store.conversations[conversationId].messages] });
    },
    removeMessage: (conversationId, messageId) => {
      const store = loadConversations();
      const conv = store.conversations[conversationId];
      if (!conv) return;
      conv.messages = conv.messages.filter((m) => m.id !== messageId);
      saveConversations(store);
      if (get().activeId === conversationId) set({ messages: [...conv.messages] });
    },
    takeQueued: (conversationId) => {
      const store = loadConversations();
      const conv = store.conversations[conversationId];
      if (!conv) return null;
      let from = conv.messages.length;
      while (from > 0 && conv.messages[from - 1].queued) from--;
      const taken = conv.messages.slice(from);
      if (!taken.length) return null;
      conv.messages = conv.messages.slice(0, from);
      saveConversations(store);
      if (get().activeId === conversationId) set({ messages: [...conv.messages] });
      return taken.map((m) => m.content).join('\n\n');
    },

    // ── Models & server ────────────────────────────────────────────

    setModels: (listed: ModelInfo[]) =>
      set((state) => {
        const handed = state.settings.handedModel;
        const models =
          handed && !listed.some((m) => m.id === handed)
            ? [...listed, { id: handed, object: 'model', created: 0, owned_by: 'pronis' }]
            : listed;
        // Ollama returns embed-only models (e.g. nomic-embed-text) in the
        // same list as chat models. Auto-picking models[0] selected the
        // embedder and every chat failed with HTTP 400 "does not support
        // chat". Prefer a real chat model for selection / fallback.
        const chatModels = models.filter((m) => !isEmbedOnlyModel(m.id));
        const preferred =
          (state.settings.defaultModel &&
            chatModels.some((m) => m.id === state.settings.defaultModel) &&
            state.settings.defaultModel) ||
          chatModels[0]?.id ||
          models.find((m) => !isEmbedOnlyModel(m.id))?.id ||
          '';

        const currentIsBad =
          !!state.selectedModel && isEmbedOnlyModel(state.selectedModel);
        const currentMissing =
          !!state.selectedModel &&
          !models.some((m) => m.id === state.selectedModel);

        if (!state.selectedModel || currentIsBad || currentMissing) {
          // Prefer a real chat model. If none exist, clear a bad/missing
          // selection rather than keeping an embed-only id that 400s on chat.
          return {
            models,
            selectedModel: preferred,
          };
        }
        return { models };
      }),
    setModelsLoading: (loading: boolean) => set({ modelsLoading: loading }),
    setSelectedModel: (model: string) => set({ selectedModel: model }),
    setServerInfo: (info: ServerInfo | null) => set({ serverInfo: info }),
    setSavings: (data: SavingsData | null) => set({ savings: data }),
    incrementSavings: (usage: TokenUsage) => {
      const cur = get().savings;
      const prompt = usage.prompt_tokens ?? 0;
      const completion = usage.completion_tokens ?? 0;
      const total = usage.total_tokens ?? prompt + completion;
      set({
        savings: {
          total_calls: (cur?.total_calls ?? 0) + 1,
          total_prompt_tokens: (cur?.total_prompt_tokens ?? 0) + prompt,
          total_completion_tokens: (cur?.total_completion_tokens ?? 0) + completion,
          total_tokens: (cur?.total_tokens ?? 0) + total,
          local_cost: cur?.local_cost ?? 0,
          per_provider: cur?.per_provider ?? [],
          token_counting_version: cur?.token_counting_version,
        },
      });
    },

    liveEnergy: null,
    setLiveEnergy: (data: LiveEnergyMetrics | null) => set({ liveEnergy: data }),

    cachedConnectors: null,
    setCachedConnectors: (list) => set({ cachedConnectors: list }),

    // ── Settings ───────────────────────────────────────────────────

    updateSettings: (partial: Partial<Settings>) => {
      const updated = { ...get().settings, ...partial };
      saveSettings(updated);
      set({ settings: updated });
    },

    // ── UI ──────────────────────────────────────────────────────────

    setCommandPaletteOpen: (open: boolean) => set({ commandPaletteOpen: open }),
    toggleSidebar: () => set((s) => ({ sidebarOpen: !s.sidebarOpen })),
    setSidebarOpen: (open: boolean) => set({ sidebarOpen: open }),
    toggleSystemPanel: () => get().setSystemPanelOpen(!get().systemPanelOpen),
    setSystemPanelOpen: (open: boolean) => {
      saveDock(open, get().dockTab);
      set({ systemPanelOpen: open });
    },
    setDockTab: (tab: DockTab) => {
      saveDock(get().systemPanelOpen, tab);
      set({ dockTab: tab });
    },
    openDock: (tab: DockTab) => {
      saveDock(true, tab);
      set({ systemPanelOpen: true, dockTab: tab });
    },
    recordApprovalDecision: (action, decision) =>
      set((s) => ({ approvalHistory: [{ action, decision, decidedAt: Date.now() }, ...s.approvalHistory].slice(0, 200) })),

    // ── Agents ─────────────────────────────────────────────────────

    managedAgents: [],
    managedAgentsLoading: false,
    selectedAgentId: null,

    setManagedAgents: (agents) => set({ managedAgents: agents }),
    setManagedAgentsLoading: (loading) => set({ managedAgentsLoading: loading }),
    setSelectedAgentId: (id) => set({ selectedAgentId: id }),

    // ── Activity ────────────────────────────────────────────────────
    activity: [],
    pushActivity: (input) => {
      set((s) => {
        const row = toActivityRow(input, s.activity);
        return row ? { activity: appendActivity(s.activity, row) } : {};
      });
      // the one agent socket feeds both: a finished run is a row and a notification
      if (input.source === 'agent') get().pushNotification({ source: 'run', event: input.event });
    },
    addLogEntry: (entry) => get().pushActivity({ source: 'log', entry, id: generateId() }),
    clearActivity: () => set({ activity: [] }),

    // ── Notifications ───────────────────────────────────────────────
    notifications: [],
    unreadCount: 0,
    pushNotification: (input) => set((s) => {
      if (guestNoticeHidden(input, getGuestMode(), s.settings.showAdvancedPages)) return {};
      const n = toNotification(input);
      if (!n || s.dismissedNotifications.includes(n.id)) return {};
      const notifications = appendNotification(s.notifications, n);
      return notifications === s.notifications ? {} : { notifications, unreadCount: unreadCount(notifications) };
    }),
    dismissedNotifications: [],
    // sources re-push the same offline status on every change; the id is kept so a closed one stays closed
    dismissNotification: (id) => set((s) => {
      const notifications = s.notifications.filter((n) => n.id !== id);
      return { notifications, unreadCount: unreadCount(notifications), dismissedNotifications: [id, ...s.dismissedNotifications].slice(0, NOTIFICATIONS_CAP) };
    }),
    markRead: (id) => set((s) => {
      const notifications = s.notifications.map((n) => (n.read || (id && n.id !== id) ? n : { ...n, read: true }));
      return { notifications, unreadCount: unreadCount(notifications) };
    }),

    // ── Model loading ───────────────────────────────────────────────
    modelLoading: false,
    setModelLoading: (loading) => set({ modelLoading: loading }),

    // ── Opt-in sharing ──────────────────────────────────────────────

    setOptIn: (enabled: boolean, displayName: string, email: string) => {
      const anonId = get().optInAnonId;
      localStorage.setItem(OPTIN_KEY, String(enabled));
      localStorage.setItem(OPTIN_NAME_KEY, displayName);
      localStorage.setItem(OPTIN_EMAIL_KEY, email);
      localStorage.setItem(OPTIN_ANONID_KEY, anonId);
      set({ optInEnabled: enabled, optInDisplayName: displayName, optInEmail: email });
    },
    setOptInModalOpen: (open: boolean) => set({ optInModalOpen: open }),
    markOptInModalSeen: () => {
      localStorage.setItem(OPTIN_SEEN_KEY, 'true');
      set({ optInModalSeen: true });
    },
  };
});

export { generateId };
