import { useMemo, useSyncExternalStore } from 'react';
import {
  checkHealth,
  healthState,
  fetchPendingApprovals,
  fetchSavings,
  fetchSpeechHealth,
} from './api';
import { buildWsProtocols, buildWsUrl } from './useAgentEvents';
import { hiddenInGuestMode, useGuestMode } from './guest';
import { savedLang, type Lang } from './guestGuide';
import { MODEL_DOWN } from './chat-error';
import { watchHidden, whenResumed } from './resume';
import { approvalsOverTalk } from './ownerGate';

/** `starting`: the probe failed before the engine ever answered, so the source is loading, not down. */
export type SourceState = 'ok' | 'empty' | 'offline' | 'absent' | 'starting';

export interface SourceStatus {
  id: string;
  label: string;
  state: SourceState;
  /** ms epoch of the last state transition */
  since: number;
  /** the error, verbatim, never paraphrased */
  detail?: string;
  /** route to the place it is configured */
  fix?: string;
  /** what the last successful probe brought back, for consumers that show the rows */
  data?: unknown;
}

export interface ProbeResult {
  state: SourceState;
  detail?: string;
  data?: unknown;
}

export interface SourceDef {
  id: string;
  label: string;
  /** A throw is `offline` with the message as `detail`. */
  probe: () => Promise<ProbeResult>;
  fix?: string;
  /** false short-circuits to `absent` without ever probing */
  configured?: () => boolean;
  /** what configuring it would need — the `absent` chip's detail */
  needs?: string;
  intervalMs?: number;
}

type Listener = () => void;

interface Entry {
  def: SourceDef;
  status: SourceStatus;
  listeners: Set<Listener>;
  timer: ReturnType<typeof setInterval> | null;
  inFlight: boolean;
}

export interface SourceRegistry {
  subscribe(id: string, listener: Listener): () => void;
  subscribeAll(listener: Listener): () => void;
  get(id: string): SourceStatus;
  getAll(): SourceStatus[];
  refresh(id: string): Promise<void>;
}

const DEFAULT_INTERVAL_MS = 30000;
/** A box where the engine never answers stops being "starting" after this; a fresh install takes minutes, not more. */
export const STARTING_MAX_MS = 5 * 60 * 1000;

export const startingText = (lang: Lang = savedLang()): string => (lang === 'fr' ? 'Démarrage…' : 'Starting…');

function unknownStatus(id: string): SourceStatus {
  return { id, label: id, state: 'absent', since: 0, detail: `No source registered as "${id}"` };
}

/**
 * One poll loop per source id, shared by every subscriber. The loop starts
 * with the first subscriber and stops with the last, so an unmounted surface
 * never keeps a probe alive.
 */
export function createSourceRegistry(defs: SourceDef[], now: () => number = Date.now): SourceRegistry {
  const entries = new Map<string, Entry>();
  const created = now();
  let engineAnswered = false;
  const allListeners = new Set<Listener>();
  let snapshot: SourceStatus[] = [];
  // useSyncExternalStore compares snapshots by identity, so an unregistered id must answer the same object every time.
  const unknown = new Map<string, SourceStatus>();
  const missing = (id: string) => {
    let s = unknown.get(id);
    if (!s) unknown.set(id, (s = unknownStatus(id)));
    return s;
  };

  for (const def of defs) {
    entries.set(def.id, {
      def,
      status: { id: def.id, label: def.label, state: 'empty', since: now(), fix: def.fix },
      listeners: new Set(),
      timer: null,
      inFlight: false,
    });
  }
  const rebuild = () => {
    snapshot = [...entries.values()].map((e) => e.status);
  };
  rebuild();

  const set = (entry: Entry, result: ProbeResult) => {
    const prev = entry.status;
    const changed =
      prev.state !== result.state ||
      prev.detail !== result.detail ||
      JSON.stringify(prev.data) !== JSON.stringify(result.data);
    if (!changed) return;
    entry.status = {
      ...prev,
      state: result.state,
      detail: result.detail,
      data: result.data,
      since: prev.state === result.state ? prev.since : now(),
    };
    rebuild();
    entry.listeners.forEach((l) => l());
    allListeners.forEach((l) => l());
  };

  const probe = async (entry: Entry) => {
    if (entry.inFlight) return;
    const { def } = entry;
    if (def.configured && !def.configured()) {
      set(entry, { state: 'absent', detail: def.needs });
      return;
    }
    entry.inFlight = true;
    const watch = watchHidden();
    let result: ProbeResult;
    try {
      result = await def.probe();
    } catch (err) {
      result = { state: 'offline', detail: err instanceof Error ? err.message : String(err) };
    }
    const cut = watch.cut();
    watch.stop();
    entry.inFlight = false;
    if (result.state === 'offline' && cut) {
      // The OS suspended the page under this probe: its socket died, the backend did not.
      // Keep the last status and ask again once the app is back.
      void whenResumed().then(() => probe(entry));
      return;
    }
    if (def.id === 'api' && (result.state !== 'offline' || result.detail === MODEL_DOWN) && !engineAnswered) {
      engineAnswered = true;
      // what failed while the engine booted is asked again now, not at the next 30 s tick
      for (const e of entries.values()) if (e.status.state === 'starting') void probe(e);
    }
    if (result.state === 'offline' && entries.has('api') && !engineAnswered && now() - created < STARTING_MAX_MS) {
      result = { ...result, state: 'starting' };
    }
    set(entry, result.state === 'absent' && !result.detail ? { ...result, detail: def.needs } : result);
  };

  const start = (entry: Entry) => {
    if (entry.timer) return;
    void probe(entry);
    entry.timer = setInterval(() => void probe(entry), entry.def.intervalMs ?? DEFAULT_INTERVAL_MS);
  };
  const stopIfIdle = (entry: Entry) => {
    if (entry.listeners.size > 0 || !entry.timer) return;
    clearInterval(entry.timer);
    entry.timer = null;
  };

  const subscribe = (id: string, listener: Listener) => {
    const entry = entries.get(id);
    if (!entry) return () => {};
    entry.listeners.add(listener);
    start(entry);
    return () => {
      entry.listeners.delete(listener);
      stopIfIdle(entry);
    };
  };

  return {
    subscribe,
    subscribeAll(listener) {
      allListeners.add(listener);
      const unsubs = [...entries.keys()].map((id) => subscribe(id, () => {}));
      return () => {
        allListeners.delete(listener);
        unsubs.forEach((u) => u());
      };
    },
    get: (id) => entries.get(id)?.status ?? missing(id),
    getAll: () => snapshot,
    refresh: async (id) => {
      const entry = entries.get(id);
      if (entry) await probe(entry);
    },
  };
}

// ---------------------------------------------------------------------------
// The sources this install knows about
// ---------------------------------------------------------------------------

function probeWebSocket(): Promise<ProbeResult> {
  return new Promise((resolve, reject) => {
    let ws: WebSocket;
    try {
      ws = new WebSocket(buildWsUrl(), buildWsProtocols());
    } catch (err) {
      reject(err);
      return;
    }
    const timer = setTimeout(() => {
      ws.close();
      reject(new Error('WebSocket open timed out after 5s'));
    }, 5000);
    ws.onopen = () => {
      clearTimeout(timer);
      ws.close();
      resolve({ state: 'ok' });
    };
    ws.onerror = () => {
      clearTimeout(timer);
      reject(new Error(`WebSocket to ${buildWsUrl()} failed to open`));
    };
  });
}

const gatewayUrl = (): string => (import.meta.env.VITE_AGUI_URL as string | undefined) ?? '';

export const SOURCES: SourceDef[] = [
  {
    id: 'api',
    label: 'Pronis engine',
    fix: '/settings',
    probe: async () => {
      const h = await healthState();
      return h === 'ok' ? { state: 'ok' } : { state: 'offline', detail: h === 'model-down' ? MODEL_DOWN : 'unreachable' };
    },
  },
  {
    id: 'agents-ws',
    label: 'Agent event stream',
    fix: '/settings',
    configured: () => !import.meta.env.VITE_REMOTE_AGENT,
    needs: 'a door that serves websockets',
    probe: probeWebSocket,
  },
  {
    id: 'approvals',
    label: 'Approvals',
    fix: '/settings',
    intervalMs: 10000,
    probe: async () => {
      // The phone owner's approvals come over the Talk socket; `/agent` is his small per-login engine.
      const pending = approvalsOverTalk()
        ? (await import('./talkLive')).pendingApprovals()
        : await fetchPendingApprovals();
      return { state: pending.length ? 'ok' : 'empty', data: pending };
    },
  },
  {
    id: 'speech',
    label: 'Speech backend',
    fix: '/settings',
    needs: 'a speech backend enabled on the server',
    probe: async () => {
      const health = await fetchSpeechHealth();
      if (health.available) return { state: 'ok' };
      // fetchSpeechHealth answers "unavailable" for a dead backend too; only a
      // reachable backend can say the speech route is genuinely not configured.
      if (!(await checkHealth())) return { state: 'offline', detail: 'unreachable' };
      return { state: 'absent', detail: health.reason };
    },
  },
  {
    id: 'savings',
    label: 'Energy and cost',
    fix: '/settings',
    probe: async () => ({ state: (await fetchSavings()).total_calls > 0 ? 'ok' : 'empty' }),
  },
  {
    id: 'gateway',
    label: 'Gateway',
    fix: '/settings',
    configured: () => gatewayUrl() !== '',
    needs: 'VITE_AGUI_URL set at build time',
    probe: async () => {
      const res = await fetch(gatewayUrl(), { cache: 'no-store' });
      return res.ok ? { state: 'ok' } : { state: 'offline', detail: `HTTP ${res.status}` };
    },
  },
];

export const registry: SourceRegistry = createSourceRegistry(SOURCES);

/**
 * Runs `load` once source `id` is ok, and again on its next ok until one run succeeds:
 * a value fetched only at mount is lost on a fresh install, where the engine takes minutes to start.
 */
export function loadWhenOk(reg: SourceRegistry, id: string, load: () => Promise<unknown>): () => void {
  let done = false;
  let busy = false;
  const tick = () => {
    if (done || busy || reg.get(id).state !== 'ok') return;
    busy = true;
    load()
      .then(() => {
        done = true;
      })
      .catch(() => {})
      .finally(() => {
        busy = false;
      });
  };
  const unsubscribe = reg.subscribe(id, tick);
  tick();
  return unsubscribe;
}

/** Subscribes a component to one source. Every consumer shares the same poll. */
export function useSource(id: string): SourceStatus {
  return useSyncExternalStore(
    (listener) => registry.subscribe(id, listener),
    () => registry.get(id),
    () => registry.get(id),
  );
}

/** Every status, for the ribbon chips and the cockpit strip. */
export function useSourceRegistry(): readonly SourceStatus[] {
  const all = useSyncExternalStore(
    (listener) => registry.subscribeAll(listener),
    () => registry.getAll(),
    () => registry.getAll(),
  );
  const guest = useGuestMode();
  return useMemo(() => hiddenInGuestMode(all, guest), [all, guest]);
}

/** "12s", "3m", "2h" — how long a source has been in its current state. */
export function durationSince(since: number, now: number = Date.now()): string {
  const s = Math.max(0, Math.floor((now - since) / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h`;
}
