import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RESUME_SETTLE_MS } from './resume';
import { streamChat } from './sse';
import { createSourceRegistry } from './sources';

vi.mock('./api', () => ({
  getBase: () => '',
  authHeaders: (h: Record<string, string>) => h,
  checkHealth: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  fetchSavings: vi.fn(),
  fetchSpeechHealth: vi.fn(),
}));
vi.mock('./useAgentEvents', () => ({ buildWsUrl: vi.fn(), buildWsProtocols: vi.fn() }));

// A page the test can send to the background and bring back.
const doc = Object.assign(new EventTarget(), { hidden: false });
const setHidden = (hidden: boolean) => {
  doc.hidden = hidden;
  doc.dispatchEvent(new Event('visibilitychange'));
};

const sse = (...f: string[]) => {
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
const request = { model: 'm', messages: [{ role: 'user', content: 'hi' }], stream: true as const };
const collect = async (it: AsyncGenerator<{ event?: string; data: string }>) => {
  const out: string[] = [];
  for await (const ev of it) out.push(ev.event ?? ev.data);
  return out;
};

beforeEach(() => {
  doc.hidden = false;
  vi.stubGlobal('document', doc);
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('a chat cut while the app is in the background', () => {
  it('is sent again once the app is back, not shown as a network error', async () => {
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () => {
        setHidden(true); // Android suspends the WebView; the socket dies.
        throw new TypeError('Failed to fetch');
      })
      .mockResolvedValueOnce(sse('data: {"a":1}\n\n', 'data: [DONE]\n\n'));
    vi.stubGlobal('fetch', fetchMock);

    const done = collect(streamChat(request));
    await vi.advanceTimersByTimeAsync(RESUME_SETTLE_MS * 2);
    expect(fetchMock).toHaveBeenCalledTimes(1); // still waiting: the page is hidden
    setHidden(false);
    await vi.advanceTimersByTimeAsync(RESUME_SETTLE_MS);

    expect(await done).toEqual(['{"a":1}']);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('tells the caller to start the answer over when part of it had arrived', async () => {
    const enc = new TextEncoder();
    const cut = new Response(
      new ReadableStream({
        start(c) {
          c.enqueue(enc.encode('data: {"part":1}\n\n'));
        },
        pull() {
          setHidden(true);
          return Promise.reject(new TypeError('network error'));
        },
      }),
    );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(cut).mockResolvedValueOnce(sse('data: {"whole":1}\n\n')));

    const done = collect(streamChat(request));
    await vi.advanceTimersByTimeAsync(0);
    setHidden(false);
    await vi.advanceTimersByTimeAsync(RESUME_SETTLE_MS);
    expect(await done).toEqual(['{"part":1}', 'restart', '{"whole":1}']);
  });

  it('still shows a network error when the app never left the foreground', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(collect(streamChat(request))).rejects.toThrow('Failed to fetch');
  });

  it('still shows a refusal from the door', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('no', { status: 403 })));
    await expect(collect(streamChat(request))).rejects.toThrow('Chat request failed: 403');
  });
});

describe('a poll cut while the app is in the background', () => {
  it('keeps its last status and asks again on resume instead of going offline', async () => {
    let next: () => Promise<{ state: 'ok' }> = async () => ({ state: 'ok' });
    const reg = createSourceRegistry([
      { id: 'x', label: 'X', probe: vi.fn(() => next()), intervalMs: 60_000, fix: '/settings' },
    ]);
    reg.subscribe('x', () => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(reg.get('x').state).toBe('ok');

    next = async () => {
      setHidden(true);
      throw new TypeError('Failed to fetch');
    };
    await vi.advanceTimersByTimeAsync(60_000);
    expect(reg.get('x').state).toBe('ok'); // not 'offline'

    next = async () => ({ state: 'ok' });
    setHidden(false);
    await vi.advanceTimersByTimeAsync(RESUME_SETTLE_MS);
    expect(reg.get('x').state).toBe('ok');
  });

  it('still reports offline when the backend is down with the app in the foreground', async () => {
    const reg = createSourceRegistry([
      { id: 'x', label: 'X', probe: async () => { throw new Error('refused'); }, intervalMs: 60_000, fix: '/s' },
    ]);
    reg.subscribe('x', () => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(reg.get('x')).toMatchObject({ state: 'offline', detail: 'refused' });
  });
});
