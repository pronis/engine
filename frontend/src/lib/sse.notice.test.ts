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
});
