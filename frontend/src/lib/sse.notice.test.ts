import { afterEach, describe, expect, it, vi } from 'vitest';
import { readNotice, streamChat } from './sse';

const frames = (...f: string[]) => {
  const enc = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(c) {
        for (const x of f) c.enqueue(enc.encode(x));
        c.close();
      },
    }),
  );
};

afterEach(() => vi.unstubAllGlobals());

describe('readNotice', () => {
  it('reads a status frame and an error frame', () => {
    expect(readNotice({ event: 'status', data: '{"message":"Reading the document section by section…"}' }))
      .toEqual({ kind: 'status', message: 'Reading the document section by section…' });
    expect(readNotice({ event: 'error', data: '{"message":"too long"}' }))
      .toEqual({ kind: 'error', message: 'too long' });
  });

  it('carries the door’s queue detail beside the message', () => {
    const queue = { ahead: 2, owner_requests: 1, friend_answered: false, friends_ahead: 1 };
    expect(readNotice({ event: 'status', data: JSON.stringify({ message: 'Waiting', queue }) }))
      .toEqual({ kind: 'status', message: 'Waiting', queue });
    expect(readNotice({ event: 'status', data: '{"message":"Waiting","queue":{"ahead":"x"}}' }))
      .toEqual({ kind: 'status', message: 'Waiting' });
  });

  it('leaves chunks and other named events alone', () => {
    expect(readNotice({ data: '{"choices":[]}' })).toBeNull();
    expect(readNotice({ event: 'tool_call_start', data: '{}' })).toBeNull();
    expect(readNotice({ event: 'status', data: 'not json' })).toBeNull();
  });

  it('an error frame without a readable message still reports an error', () => {
    expect(readNotice({ event: 'error', data: '{}' })?.kind).toBe('error');
  });

  it('streamChat delivers the status frame first, then the chunks', async () => {
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        frames(
          'event: status\ndata: {"message":"Reading the document section by section…"}\n\n',
          'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
          'data: [DONE]\n\n',
        ),
      ),
    );
    const seen = [];
    for await (const ev of streamChat({ model: 'm', messages: [], stream: true })) seen.push(readNotice(ev)?.kind ?? 'chunk');
    expect(seen).toEqual(['status', 'chunk']);
  });

  it('keeps an event name when the frame is cut between reads, as WebKitGTK cuts it', async () => {
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        frames(
          'event: tool_call_start\ndata: {"tool": "document_write", "argu',
          'ments": "{}"}\n\nevent: tool_call_end\ndata: {"tool": "document_write", "metadata": {"document": "ab',
          'c"}}\n\ndata: [DONE]\n\n',
        ),
      ),
    );
    const seen = [];
    for await (const ev of streamChat({ model: 'm', messages: [], stream: true })) seen.push([ev.event, JSON.parse(ev.data).tool]);
    expect(seen).toEqual([['tool_call_start', 'document_write'], ['tool_call_end', 'document_write']]);
  });

  it('a queued status line shows as the phase until content arrives', async () => {
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        frames(
          'event: status\ndata: {"message":"Waiting for the shared model \u2014 2 ahead"}\n\n',
          'event: status\ndata: {"message":"Waiting for the shared model \u2014 next"}\n\n',
          'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
          'data: [DONE]\n\n',
        ),
      ),
    );
    // The same reduction InputArea applies: a notice sets the phase, content clears it.
    let phase = '';
    const phases: string[] = [];
    for await (const ev of streamChat({ model: 'm', messages: [], stream: true })) {
      const notice = readNotice(ev);
      if (notice?.kind === 'status') phase = notice.message;
      else if (JSON.parse(ev.data).choices?.[0]?.delta?.content) phase = '';
      phases.push(phase);
    }
    expect(phases).toEqual([
      'Waiting for the shared model \u2014 2 ahead',
      'Waiting for the shared model \u2014 next',
      '',
    ]);
  });
});
