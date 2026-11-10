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
async function load(opts: { guest: boolean; mode?: string }) {
  vi.resetModules();
  const storage = memoryStorage();
  if (opts.mode) storage.setItem('openjarvis-settings', JSON.stringify({ shareReviews: opts.mode }));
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
  const { useAppStore } = await import('./store');
  return { reviews, useAppStore, fetchMock, storage };
}

describe('anonymous reviews', () => {
  beforeEach(() => vi.unstubAllEnvs());
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('sends nothing while the guest has not answered', async () => {
    const { reviews, useAppStore, fetchMock } = await load({ guest: true });
    expect(useAppStore.getState().settings.shareReviews).toBe('unset');
    await reviews.shareReview('q', 'a', 'm');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends exactly four fields to the door once a completed answer is shared', async () => {
    const { reviews, fetchMock } = await load({ guest: true, mode: 'on' });
    await reviews.shareReview('what is 2+2', '4', 'some-model');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${DOOR}/reviews`);
    expect(init.method).toBe('POST');
    expect(Object.keys(init.headers)).toEqual(['Content-Type']);
    expect(JSON.parse(init.body)).toEqual({
      question: 'what is 2+2',
      answer: '4',
      model: 'some-model',
      app_version: '1.0.11',
    });
  });

  it('truncates to the door limits', async () => {
    const { reviews, fetchMock } = await load({ guest: true, mode: 'on' });
    await reviews.shareReview('q'.repeat(40000), 'a'.repeat(40000), 'm'.repeat(300));
    const body = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect([body.question.length, body.answer.length, body.model.length]).toEqual([32000, 32000, 200]);
  });

  it('sends nothing once declined', async () => {
    const { reviews, fetchMock } = await load({ guest: true, mode: 'off' });
    await reviews.shareReview('q', 'a', 'm');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends nothing in a build that has no door', async () => {
    const { reviews, fetchMock } = await load({ guest: false, mode: 'on' });
    expect(await reviews.reviewDoor()).toBeNull();
    await reviews.shareReview('q', 'a', 'm');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('drops a failed send silently', async () => {
    const { reviews, fetchMock } = await load({ guest: true, mode: 'on' });
    fetchMock.mockRejectedValue(new Error('offline'));
    await expect(reviews.shareReview('q', 'a', 'm')).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('the chat sends only after a completed answer, never a cancelled or failed one', async () => {
    const src: string = (await import('../components/Chat/InputArea.tsx?raw')).default;
    // `answered` is cleared by the catch block (cancel, error) and by an empty answer
    const sends = src.match(/if \(answered\) \{[^}]*shareReview\(splitComposed\(content\)\.typed, accumulatedContent, selectedModel\)/);
    expect(sends).not.toBeNull();
    expect(src.match(/shareReview\(/g)).toHaveLength(1);
    const catchAt = src.indexOf("if (err.name === 'AbortError')");
    expect(src.slice(catchAt, src.indexOf('} finally {', catchAt))).toContain('answered = false');
  });

  it('the owner name comes from the door, empty on failure', async () => {
    const { reviews, fetchMock } = await load({ guest: true });
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ owner: ' Sam ' }) });
    expect(await reviews.fetchOwner(DOOR)).toBe('Sam');
    fetchMock.mockRejectedValueOnce(new Error('x'));
    expect(await reviews.fetchOwner(DOOR)).toBe('');
  });

  it('uses the full verbatim text with the fallback owner phrase', async () => {
    const { reviews } = await load({ guest: true });
    const en = reviews.reviewText('en', '');
    expect(en.title).toBe('Help improve this assistant?');
    expect(en.body).toContain("sent to the owner's laptop");
    expect(en.body).toContain('The owner reads them');
    const fr = reviews.reviewText('fr', '');
    expect(fr.body).toContain("sur l'ordinateur du propriétaire");
    expect(fr.body).toContain('Le propriétaire les lit');
    expect(reviews.reviewText('fr', 'Sam').body).toContain("l'ordinateur de Sam");
  });
});
