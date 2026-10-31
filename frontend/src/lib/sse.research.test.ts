import { afterEach, beforeEach, expect, it, vi } from 'vitest';

// Deep Research names the conversation's first message, which keys the
// conversation's taint on the server: web content the research brought in
// must still make the next chat turn's risky actions ask for approval.

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.resetModules();
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(
    new Response('data: {"type":"done","usage":{}}\n\n', { status: 200 }),
  );
  globalThis.fetch = fetchMock;
  const store = new Map<string, string>();
  (globalThis as unknown as { localStorage: Storage }).localStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
    key: () => null,
    length: 0,
  };
});

afterEach(() => {
  vi.restoreAllMocks();
});

async function sentBody(...args: [string, string?, AbortSignal?, string?]) {
  const { streamResearch } = await import('./sse');
  for await (const _ of streamResearch(...args)) {
    // drain
  }
  return JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
}

it('sends the first message beside the query', async () => {
  expect(await sentBody('boiling point?', 'm', undefined, 'hello')).toEqual({
    query: 'boiling point?',
    model: 'm',
    first_message: 'hello',
  });
});

it('leaves it out when there is none', async () => {
  expect(await sentBody('q')).toEqual({ query: 'q' });
});
