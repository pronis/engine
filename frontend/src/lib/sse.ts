import type { QueueInfo, ResearchEvent, SSEEvent } from '../types';
import { getBase, authHeaders } from './api';
import { chatErrorFromResponse } from './chat-error';
import { handleSignedOut } from './door';
import { watchHidden, whenResumed } from './resume';
import { timeZoneHeaders } from './timezone';

export interface ChatRequest {
  model: string;
  messages: Array<{ role: string; content: string; images?: string[] }>;
  stream: true;
  temperature?: number;
  max_tokens?: number;
  // A tool the turn must call: 'image_generate' or 'video_generate' while that chip is on.
  use_tool?: string;
}

// A request the OS cut while the app was in the background is sent again once it is
// back, this many times at most. The engine answers a fresh request from scratch, so
// the caller hears a `restart` frame first when part of the answer had already come.
const RESUME_RETRIES = 2;

export async function* streamChat(
  request: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<SSEEvent> {
  let started = false;
  for (let attempt = 0; ; attempt++) {
    const watch = watchHidden();
    try {
      for await (const ev of streamChatOnce(request, signal)) {
        started = true;
        yield ev;
      }
      return;
    } catch (err) {
      const cut = watch.cut();
      // Only a network failure of a request the app's suspension cut: a refusal
      // (`Chat request failed: 4xx`) or a user's abort is shown as it is.
      if (!(err instanceof TypeError) || !cut || attempt >= RESUME_RETRIES || signal?.aborted) {
        throw err;
      }
    } finally {
      watch.stop();
    }
    await whenResumed(signal);
    if (started) yield { event: 'restart', data: '{}' };
    started = false;
  }
}

async function* streamChatOnce(
  request: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const base = getBase();
  const url = `${base}/v1/chat/completions`;
  const response = await fetch(url, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json', ...timeZoneHeaders() }, url),
    body: JSON.stringify(request),
    signal,
  });

  if (response.status === 401) await handleSignedOut(response, url);
  if (!response.ok) {
    throw await chatErrorFromResponse(response);
  }

  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  // Outlives a read: WebKitGTK cuts a frame between its event and data lines.
  let currentEvent: string | undefined;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('event: ')) {
          currentEvent = line.slice(7).trim();
        } else if (line.startsWith('data: ')) {
          const data = line.slice(6);
          if (data === '[DONE]') return;
          yield { event: currentEvent, data };
          currentEvent = undefined;
        } else if (line.trim() === '') {
          currentEvent = undefined;
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export async function* streamResearch(
  query: string,
  model?: string,
  signal?: AbortSignal,
  // The conversation's first user message: the server keys the conversation's
  // taint on it, so web content from the research reaches the next chat turn.
  firstMessage?: string,
): AsyncGenerator<ResearchEvent> {
  // /api/research is mounted at the server root — strip any trailing /v1
  // from the base so configurations like "http://host:8000/v1" still resolve.
  const base = getBase().replace(/\/v1\/?$/, '');
  const url = `${base}/api/research`;
  const response = await fetch(url, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }, url),
    body: JSON.stringify({
      query,
      ...(model ? { model } : {}),
      ...(firstMessage ? { first_message: firstMessage } : {}),
    }),
    signal,
  });

  if (response.status === 401) await handleSignedOut(response, url);
  if (!response.ok) {
    throw new Error(`Research request failed: ${response.status}`);
  }

  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const data = line.slice(6);
        if (data === '[DONE]') return;
        try {
          const parsed = JSON.parse(data) as ResearchEvent;
          yield parsed;
          if (parsed.type === 'done') return;
        } catch {
          // skip malformed chunks
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// The engine announces what it is doing before the first token (`status`) and
// reports a failure it hit before streaming began (`error`) as named frames.
/** The answer text after one stream event. A tool call starts it over: what the model wrote
 * before it narrated its step ("Let me search…"), and the step shows in its tool card. */
export function answerAfter(text: string, event: string | undefined, content?: string): string {
  if (event === 'tool_call_start') return '';
  return content ? text + content : text;
}

export function readNotice(
  ev: SSEEvent,
): { kind: 'status' | 'error'; message: string; queue?: QueueInfo } | null {
  if (ev.event !== 'status' && ev.event !== 'error') return null;
  try {
    const data = JSON.parse(ev.data);
    const message = data?.message;
    const q = data?.queue;
    const queue = ev.event === 'status' && q && typeof q.ahead === 'number' ? (q as QueueInfo) : undefined;
    if (typeof message === 'string' && message) return { kind: ev.event, message, ...(queue && { queue }) };
  } catch {
    // Fall through to the generic error below.
  }
  return ev.event === 'error' ? { kind: 'error', message: 'The server reported an error.' } : null;
}
