import type { LogEntry, ToolCallInfo } from '../types';
import type { AgentEvent } from './useAgentEvents';
import { serializeToolCallArguments } from './tool-call';

export type ActivityKind = 'run' | 'tool' | 'model' | 'chat' | 'server';
export type ActivityStatus = 'running' | 'success' | 'error' | 'warn' | 'info';

export interface ActivityRow {
  id: string;
  kind: ActivityKind;
  label: string;
  detail: string;
  /** ms epoch of the row's first appearance; an amendment keeps it */
  ts: number;
  status: ActivityStatus;
}

/** The three shapes the app already produces, tagged by where they come from. */
export type ActivityInput =
  | { source: 'agent'; event: AgentEvent }
  | { source: 'tool'; call: ToolCallInfo }
  | { source: 'log'; entry: LogEntry; id?: string };

export const ACTIVITY_CAP = 300;
export const DETAIL_MAX = 240;

export const ACTIVITY_KINDS: ActivityKind[] = ['run', 'tool', 'model', 'chat', 'server'];

const LOG_KIND: Record<LogEntry['category'], ActivityKind> = {
  server: 'server',
  model: 'model',
  chat: 'chat',
  tool: 'tool',
};

const LOG_STATUS: Record<LogEntry['level'], ActivityStatus> = {
  info: 'info',
  warn: 'warn',
  error: 'error',
};

export function truncate(text: string, max: number = DETAIL_MAX): string {
  const oneLine = text.replace(/\s+/g, ' ').trim();
  return oneLine.length > max ? `${oneLine.slice(0, max - 1)}…` : oneLine;
}

// The event bus stamps seconds; the browser stamps milliseconds.
const toMs = (ts: number): number => (ts < 1e12 ? Math.round(ts * 1000) : Math.round(ts));

const str = (v: unknown, fallback = ''): string => (v == null ? fallback : String(v));

/** The most recent still-running row whose id starts with `prefix`, so an end event lands on its start. */
function openRow(existing: readonly ActivityRow[], prefix: string): ActivityRow | undefined {
  for (let i = existing.length - 1; i >= 0; i--) {
    const row = existing[i];
    if (row.status === 'running' && row.id.startsWith(prefix)) return row;
  }
  return undefined;
}

function fromAgentEvent(event: AgentEvent, existing: readonly ActivityRow[]): ActivityRow | null {
  const data = event.data ?? {};
  const ts = toMs(event.timestamp);
  const agent = str(data.agent_id ?? data.agent);
  const agentLabel = str(data.agent_name, agent || 'agent');

  switch (event.type) {
    case 'agent_tick_start':
      return { id: `run:${agent}:${ts}`, kind: 'run', label: agentLabel, detail: 'Run started', ts, status: 'running' };
    case 'agent_tick_end': {
      const open = openRow(existing, `run:${agent}:`);
      const duration = typeof data.duration === 'number' ? ` in ${data.duration.toFixed(1)}s` : '';
      return {
        id: open?.id ?? `run:${agent}:${ts}`,
        kind: 'run',
        label: open?.label ?? agentLabel,
        detail: `Run finished${duration}`,
        ts,
        status: 'success',
      };
    }
    case 'agent_tick_error': {
      const open = openRow(existing, `run:${agent}:`);
      return {
        id: open?.id ?? `run:${agent}:${ts}`,
        kind: 'run',
        label: open?.label ?? agentLabel,
        detail: truncate(`Run failed: ${str(data.error, 'no detail')}`),
        ts,
        status: 'error',
      };
    }
    case 'tool_call_start': {
      const tool = str(data.tool, 'tool');
      return {
        id: `tool:${agent}:${tool}:${ts}`,
        kind: 'tool',
        label: tool,
        detail: truncate(serializeToolCallArguments(data.arguments ?? data.args)),
        ts,
        status: 'running',
      };
    }
    case 'tool_call_end': {
      const tool = str(data.tool, 'tool');
      const open = openRow(existing, `tool:${agent}:${tool}:`);
      const result = typeof data.result === 'string' ? data.result : '';
      const args = open?.detail ?? '';
      return {
        id: open?.id ?? `tool:${agent}:${tool}:${ts}`,
        kind: 'tool',
        label: tool,
        detail: truncate(result ? (args ? `${args} → ${result}` : result) : args),
        ts,
        status: data.success === false ? 'error' : 'success',
      };
    }
    case 'inference_start':
      return { id: `model:${agent}:${ts}`, kind: 'model', label: agentLabel, detail: 'Inference started', ts, status: 'running' };
    case 'inference_end': {
      const open = openRow(existing, `model:${agent}:`);
      return { id: open?.id ?? `model:${agent}:${ts}`, kind: 'model', label: open?.label ?? agentLabel, detail: 'Inference finished', ts, status: 'success' };
    }
    default: {
      // Budget, stall, message, checkpoint: one informational row each.
      const alarming = /error|exceeded|stall/.test(event.type);
      return {
        id: `${event.type}:${agent}:${ts}`,
        kind: 'run',
        label: agentLabel,
        detail: truncate(`${event.type.replace(/_/g, ' ')}${data.error ? `: ${str(data.error)}` : ''}`),
        ts,
        status: alarming ? 'error' : 'info',
      };
    }
  }
}

function fromToolCall(call: ToolCallInfo, existing: readonly ActivityRow[]): ActivityRow {
  const id = `tool:${call.id}`;
  const prior = existing.find((r) => r.id === id);
  const args = truncate(call.arguments);
  const result = call.result ? ` → ${call.result}` : '';
  return {
    id,
    kind: 'tool',
    label: call.tool,
    detail: truncate(`${args}${result}`),
    ts: prior?.ts ?? Date.now(),
    status: call.status,
  };
}

function fromLogEntry(entry: LogEntry, id?: string): ActivityRow {
  return {
    id: id ?? `log:${entry.timestamp}:${entry.category}:${entry.message}`,
    kind: LOG_KIND[entry.category] ?? 'server',
    label: entry.category,
    detail: truncate(entry.message),
    ts: entry.timestamp,
    status: LOG_STATUS[entry.level] ?? 'info',
  };
}

/**
 * One row from any of the three shapes. `existing` is the buffer as it stands,
 * so an end event can name the row its start opened and land on it.
 */
export function toActivityRow(input: ActivityInput, existing: readonly ActivityRow[] = []): ActivityRow | null {
  switch (input.source) {
    case 'agent':
      return fromAgentEvent(input.event, existing);
    case 'tool':
      return fromToolCall(input.call, existing);
    case 'log':
      return fromLogEntry(input.entry, input.id);
  }
}

/** Appends, or amends in place when the id is already there; never longer than `cap`. */
export function appendActivity(rows: readonly ActivityRow[], row: ActivityRow, cap: number = ACTIVITY_CAP): ActivityRow[] {
  const at = rows.findIndex((r) => r.id === row.id);
  if (at >= 0) {
    const next = rows.slice();
    next[at] = { ...rows[at], ...row, ts: rows[at].ts };
    return next;
  }
  const next = rows.length >= cap ? rows.slice(rows.length - cap + 1) : rows.slice();
  next.push(row);
  return next;
}

/** Feeds a sequence through the buffer — what the store does one input at a time. */
export function reduceActivity(inputs: readonly ActivityInput[], rows: readonly ActivityRow[] = [], cap: number = ACTIVITY_CAP): ActivityRow[] {
  let next = rows.slice();
  for (const input of inputs) {
    const row = toActivityRow(input, next);
    if (row) next = appendActivity(next, row, cap);
  }
  return next;
}
