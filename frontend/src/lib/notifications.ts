import { useEffect } from 'react';
import { fetchErrorAgents } from './api';
import type { ManagedAgent, PendingApproval } from './api';
import { getGuestMode, hiddenInGuestMode, sourceNoticesReady, useGuestMode } from './guest';
import { registry } from './sources';
import type { SourceRegistry, SourceStatus } from './sources';
import type { AgentEvent } from './useAgentEvents';

export type NotificationLevel = 'info' | 'success' | 'warning' | 'error';

export interface Notification {
  id: string;
  level: NotificationLevel;
  title: string;
  body: string;
  /** ms epoch */
  ts: number;
  read: boolean;
  /** where acting on it leads */
  action?: { label: string; to: string };
}

/** An AG-UI CUSTOM frame; only `name: 'notification'` is passed through. */
export interface GatewayFrame {
  type?: string;
  name: string;
  value?: unknown;
}

/** The inputs that already exist in the app, tagged by where they come from. */
export type NotificationInput =
  | { source: 'approval'; approval: PendingApproval }
  | { source: 'agent-error'; agent: ManagedAgent }
  | { source: 'source'; status: SourceStatus }
  | { source: 'run'; event: AgentEvent }
  | { source: 'gateway'; frame: GatewayFrame }
  /** an answer to a question asked from the phone's Talk, ended while another page was shown */
  | { source: 'answer'; talk: string; at: number };

export const NOTIFICATIONS_CAP = 100;
export const ERROR_AGENTS_INTERVAL_MS = 30000;

// The event bus stamps seconds; the browser stamps milliseconds.
const toMs = (ts: number): number => (ts < 1e12 ? Math.round(ts * 1000) : Math.round(ts));
const str = (v: unknown, fallback = ''): string => (v == null ? fallback : String(v));

const gatewayConfigured = (): boolean => ((import.meta.env.VITE_AGUI_URL as string | undefined) ?? '') !== '';

const LEVELS: NotificationLevel[] = ['info', 'success', 'warning', 'error'];

function fromGateway(frame: GatewayFrame, now: number): Notification | null {
  if (frame.name !== 'notification' || (frame.type && frame.type !== 'CUSTOM')) return null;
  if (!gatewayConfigured()) return null;
  const v = (frame.value && typeof frame.value === 'object' ? frame.value : {}) as Record<string, unknown>;
  const title = str(v.title).trim();
  if (!title) return null;
  const level = LEVELS.includes(v.level as NotificationLevel) ? (v.level as NotificationLevel) : 'info';
  const action = v.action && typeof v.action === 'object' ? (v.action as Record<string, unknown>) : null;
  const ts = typeof v.ts === 'number' ? toMs(v.ts) : now;
  return {
    id: `gateway:${str(v.id, `${title}:${ts}`)}`,
    level,
    title,
    body: str(v.body),
    ts,
    read: false,
    action: action && typeof action.to === 'string' ? { label: str(action.label, 'Open'), to: action.to } : undefined,
  };
}

/** One notification from any input shape, or null when the input is not news. */
export function toNotification(input: NotificationInput, now: number = Date.now()): Notification | null {
  switch (input.source) {
    case 'approval': {
      const { approval } = input;
      const ts = Date.parse(approval.created_at);
      return {
        id: `approval:${approval.id}`,
        level: 'warning',
        title: `Approval needed: ${approval.action_type}`,
        body: approval.description,
        ts: Number.isFinite(ts) ? ts : now,
        read: false,
        action: { label: 'Review', to: '/cockpit?tab=approvals' },
      };
    }
    case 'agent-error': {
      const { agent } = input;
      if (agent.status !== 'error') return null;
      return {
        // updated_at moves on every state change, so a recovered agent erroring again is new
        id: `agent-error:${agent.id}:${toMs(agent.updated_at)}`,
        level: 'error',
        title: `${agent.name} entered error`,
        body: agent.summary_memory || '',
        ts: toMs(agent.updated_at),
        read: false,
        action: { label: 'Open agent', to: '/agents' },
      };
    }
    case 'source': {
      const { status } = input;
      if (status.state !== 'offline') return null;
      return {
        // `since` moves on every transition, so offline → ok → offline is two entries
        id: `source:${status.id}:offline:${status.since}`,
        level: 'error',
        title: `${status.label} is offline`,
        body: status.detail ?? 'unreachable',
        ts: status.since,
        read: false,
        action: status.fix ? { label: 'Fix', to: status.fix } : undefined,
      };
    }
    case 'run': {
      const { event } = input;
      if (event.type !== 'agent_tick_end' && event.type !== 'agent_tick_error') return null;
      const data = event.data ?? {};
      const agent = str(data.agent_id ?? data.agent);
      const label = str(data.agent_name, agent || 'agent');
      const ts = toMs(event.timestamp);
      const failed = event.type === 'agent_tick_error';
      const duration = typeof data.duration === 'number' ? ` in ${data.duration.toFixed(1)}s` : '';
      return {
        id: `run:${agent}:${ts}`,
        level: failed ? 'error' : 'success',
        title: failed ? `${label} run failed` : `${label} run finished`,
        body: failed ? str(data.error, 'no detail') : `Run finished${duration}`,
        ts,
        read: false,
        action: { label: 'Activity', to: '/cockpit?tab=activity' },
      };
    }
    case 'gateway':
      return fromGateway(input.frame, now);
    case 'answer':
      return {
        id: `answer:${input.at}`,
        level: 'success',
        title: 'Answer ready',
        body: input.talk,
        ts: input.at,
        read: false,
        action: { label: 'Open Talk', to: '/talk' },
      };
  }
}

/**
 * Newest first, one entry per id, never longer than `cap`. Returns the same
 * array when the id is already there, so a caller can tell news from a repeat.
 */
export function appendNotification(list: readonly Notification[], n: Notification, cap: number = NOTIFICATIONS_CAP): Notification[] {
  if (list.some((x) => x.id === n.id)) return list as Notification[];
  return [n, ...list].slice(0, cap);
}

export function unreadCount(list: readonly Notification[]): number {
  return list.reduce((acc, n) => acc + (n.read ? 0 : 1), 0);
}

/** Feeds a sequence through the list — what the store does one input at a time. */
export function reduceNotifications(inputs: readonly NotificationInput[], list: readonly Notification[] = [], now?: number): Notification[] {
  let next = list as Notification[];
  for (const input of inputs) {
    const n = toNotification(input, now);
    if (n) next = appendNotification(next, n);
  }
  return next;
}

/** The registry listener that turns source states into notices; it stays quiet until the backend has answered once and every source was asked again. */
export function sourceNoticeListener(
  reg: SourceRegistry,
  guestMode: boolean | null,
  push: (input: NotificationInput) => void,
): () => void {
  let gate: 'waiting' | 'reasking' | 'open' = 'waiting';
  const listener = () => {
    if (gate === 'waiting' && guestMode !== null && reg.get('api').state === 'ok') {
      gate = 'reasking';
      // each source still holds its last answer from while the engine was down; ask again before calling it news
      void Promise.all(reg.getAll().map((s) => reg.refresh(s.id))).finally(() => {
        gate = 'open';
        listener();
      });
    }
    if (!sourceNoticesReady(guestMode, gate === 'open')) return;
    for (const status of hiddenInGuestMode(reg.getAll(), getGuestMode())) {
      push({ source: 'source', status });
      if (status.id === 'approvals' && Array.isArray(status.data)) {
        for (const approval of status.data as PendingApproval[]) push({ source: 'approval', approval });
      }
    }
  };
  return listener;
}

/**
 * Feeds the store from every input the app already has: the source registry
 * (offline transitions and the pending approvals it polls) and the error-agents
 * route while the backend answers. Runs and gateway frames arrive through
 * pushActivity and a gateway client respectively; none of these depends on another.
 */
export function useNotificationInputs(push: (input: NotificationInput) => void): void {
  const guestMode = useGuestMode();
  useEffect(() => {
    const onSources = sourceNoticeListener(registry, guestMode, push);
    const unsubscribe = registry.subscribeAll(onSources);
    onSources();

    const pollErrors = () => {
      if (registry.get('api').state !== 'ok') return;
      fetchErrorAgents()
        .then((agents) => agents.forEach((agent) => push({ source: 'agent-error', agent })))
        // the backend chip already says it; a failed poll here is not a second surface
        .catch(() => {});
    };
    pollErrors();
    const timer = setInterval(pollErrors, ERROR_AGENTS_INTERVAL_MS);
    return () => {
      unsubscribe();
      clearInterval(timer);
    };
  }, [push, guestMode]);
}
