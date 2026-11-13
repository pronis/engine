import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const DOOR = 'https://door.example.ts.net:18710';

function memoryStorage() {
  const m = new Map<string, string>();
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
    dump: () => m,
  };
}

/** A fresh module graph on a phone guest build (door from VITE_API_URL) or a non-guest one. */
async function load(opts: { guest: boolean }) {
  vi.resetModules();
  const storage = memoryStorage();
  vi.stubGlobal('localStorage', storage);
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 204 });
  vi.stubGlobal('fetch', fetchMock);
  if (opts.guest) {
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    vi.stubEnv('VITE_API_URL', `${DOOR}/agent`);
  } else {
    vi.stubEnv('VITE_REMOTE_AGENT', '');
    vi.stubEnv('VITE_API_URL', '');
  }
  vi.stubEnv('VITE_APP_VERSION', '1.0.11');
  const reviews = await import('./reviews');
  return { reviews, fetchMock };
}

describe('sharing one chat', () => {
  beforeEach(() => vi.unstubAllEnvs());
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  const msg = (role: 'user' | 'assistant', content: string, extra: object = {}) => ({ id: content + Math.random(), role, content, timestamp: 1, ...extra });
  const chat = (messages: any[], model = 'conv-model') => ({ id: 'c', title: 't', createdAt: 1, updatedAt: 1, model, messages }) as any;

  it('posts exactly four keys, turns in order, typed text only, no think tags', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const out = await reviews.shareChat(
      chat([
        msg('user', 'first\n\n---\n\n--- doc.txt\nSECRET DOC'),
        msg('assistant', '<think>hidden</think>answer one'),
        msg('user', 'second'),
        msg('assistant', 'answer two'),
      ]),
    );
    expect(out).toBe('sent');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${DOOR}/reviews`);
    expect(init.method).toBe('POST');
    expect(Object.keys(init.headers)).toEqual(['Content-Type']);
    const body = JSON.parse(init.body);
    expect(Object.keys(body).sort()).toEqual(['app_version', 'conversation', 'model', 'note']);
    expect(body.model).toBe('conv-model');
    expect(body.app_version).toBe('1.0.11');
    expect(body.note).toBe('');
    expect(body.conversation).toEqual([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'answer one' },
      { role: 'user', content: 'second' },
      { role: 'assistant', content: 'answer two' },
    ]);
  });

  it('skips empty and queued messages', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    await reviews.shareChat(chat([msg('user', 'q'), msg('assistant', ''), msg('user', 'later', { queued: true }), msg('assistant', '<think>x</think>'), msg('assistant', 'a')]));
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).conversation).toEqual([
      { role: 'user', content: 'q' },
      { role: 'assistant', content: 'a' },
    ]);
  });

  it('truncates to the door limits and keeps the last 400 turns', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const many = Array.from({ length: 250 }, (_, i) => [msg('user', `q${i}`), msg('assistant', `a${i}`)]).flat();
    many[499] = msg('assistant', 'a'.repeat(40000));
    await reviews.shareChat(chat(many, 'm'.repeat(300)));
    const body = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect(body.conversation).toHaveLength(400);
    expect(body.conversation[0].content).toBe('q50');
    expect(body.conversation[399].content).toHaveLength(32000);
    expect(body.model).toHaveLength(200);
  });

  it('answers sent on 204, limited on 429, failed on another status or a thrown fetch', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const c = chat([msg('user', 'q'), msg('assistant', 'a')]);
    expect(await reviews.shareChat(c)).toBe('sent');
    fetchMock.mockResolvedValueOnce({ ok: false, status: 429 });
    expect(await reviews.shareChat(c)).toBe('limited');
    fetchMock.mockResolvedValueOnce({ ok: false, status: 400 });
    expect(await reviews.shareChat(c)).toBe('failed');
    fetchMock.mockRejectedValueOnce(new Error('offline'));
    expect(await reviews.shareChat(c)).toBe('failed');
  });

  it('fails without fetching when there is no door', async () => {
    const { reviews, fetchMock } = await load({ guest: false });
    expect(await reviews.shareChat(chat([msg('user', 'q'), msg('assistant', 'a')]))).toBe('failed');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends the note and the index of the marked answer within the turns sent', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const a1 = { ...msg('assistant', 'one'), id: 'a1' };
    const a2 = { ...msg('assistant', 'two'), id: 'a2' };
    const c = chat([msg('user', 'q1'), msg('assistant', ''), msg('user', 'later', { queued: true }), a1, msg('user', 'q2'), a2]);
    expect(await reviews.shareChat(c, '  too long  ', 'a2')).toBe('sent');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      conversation: [
        { role: 'user', content: 'q1' },
        { role: 'assistant', content: 'one' },
        { role: 'user', content: 'q2' },
        { role: 'assistant', content: 'two' },
      ],
      model: 'conv-model',
      app_version: '1.0.11',
      note: 'too long',
      flagged: 3,
    });
  });

  it('an empty note is sent, and a marked answer that is not among the turns sends no flagged', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const c = chat([msg('user', 'q'), { ...msg('assistant', ''), id: 'gone' }, msg('assistant', 'a')]);
    await reviews.shareChat(c, '', 'gone');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).note).toBe('');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).not.toHaveProperty('flagged');
  });

  it('the flagged index follows the 400-turn cut', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    const many = Array.from({ length: 450 }, (_, i) => ({ ...msg(i % 2 ? 'assistant' : 'user', `m${i}`), id: `id${i}` }));
    await reviews.shareChat(chat(many), '', 'id449');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).flagged).toBe(399);
  });

  it('the report button shows only with a door, on a finished answer', async () => {
    const { reviews } = await load({ guest: true });
    const a = msg('assistant', 'a') as any;
    expect(reviews.reportShown(DOOR, a, false)).toBe(true);
    expect(reviews.reportShown(null, a, false)).toBe(false);
    expect(reviews.reportShown(DOOR, a, true)).toBe(false);
    expect(reviews.reportShown(DOOR, msg('user', 'q') as any, false)).toBe(false);
    expect(reviews.reportShown(DOOR, msg('assistant', 'a', { queued: true }) as any, false)).toBe(false);
    expect(reviews.reportShown(DOOR, msg('assistant', '<think>x</think>') as any, false)).toBe(false);
  });

  it('InputArea no longer sends reviews', async () => {
    const src: string = (await import('../components/Chat/InputArea.tsx?raw')).default;
    expect(src).not.toContain('shareReview');
    expect(src).not.toContain("lib/reviews'");
  });

  it('the owner name comes from the door, the remembered one on failure', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ owner: ' Sam ' }) });
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
    fetchMock.mockRejectedValueOnce(new Error('x'));
    // a door that fails after answering once gives the remembered name
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
  });

  it('the owner name is remembered and returned while the door is down', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    fetchMock.mockRejectedValueOnce(new Error('x'));
    expect(await reviews.fetchOwner(DOOR)).toBe('');
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ owner: 'Sam' }) });
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
    fetchMock.mockRejectedValueOnce(new Error('x'));
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
    fetchMock.mockResolvedValueOnce({ ok: false, status: 503 });
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
  });

  it('the owner fallback keeps the grammar in both languages', async () => {
    const { reviews } = await load({ guest: true });
    const en = reviews.reviewText('en', '');
    expect(en.body).toContain("sent to the owner's laptop");
    expect(en.body).toContain('The owner cannot see who sent it');
    expect(en.sent).toBe('Sent to the owner.');
    expect(en.unreachable).toBe("Could not reach the owner's laptop.");
    const fr = reviews.reviewText('fr', '');
    expect(fr.body).toContain("sur l'ordinateur du propriétaire");
    expect(fr.body).toContain('Le propriétaire ne peut pas');
    expect(fr.body).not.toContain('de le propriétaire');
    expect(fr.sent).toBe('Envoyé au propriétaire.');
    expect(fr.unreachable).toBe("Impossible de joindre l'ordinateur du propriétaire.");
    expect(reviews.reviewText('fr', 'Sam').sent).toBe('Envoyé à Sam.');
    expect(reviews.reviewText('en', 'Sam').sent).toBe('Sent to Sam.');
  });
});
