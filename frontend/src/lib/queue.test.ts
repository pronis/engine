import { afterEach, describe, expect, it, vi } from 'vitest';
import { busyLine, fetchQueue, queueReason, queueTitle } from './queue';

afterEach(() => vi.unstubAllGlobals());

describe('fetchQueue', () => {
  it('asks the door about the selected model and reads the counts', async () => {
    const f = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ busy: true, owner_requests: 1, friend_answered: false, friends_waiting: 2 })),
    );
    vi.stubGlobal('fetch', f);
    expect(await fetchQueue('https://door', 'a b')).toEqual({
      busy: true, owner_requests: 1, friend_answered: false, friends_waiting: 2,
    });
    expect(f).toHaveBeenCalledWith('https://door/queue?model=a%20b', { headers: {} });
  });

  it('gives null on an error status, a network failure or a body without busy', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 500 })));
    expect(await fetchQueue('https://door', 'm')).toBeNull();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('x')));
    expect(await fetchQueue('https://door', 'm')).toBeNull();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"x":1}')));
    expect(await fetchQueue('https://door', 'm')).toBeNull();
  });
});

describe('busyLine', () => {
  const b = { busy: true, owner_requests: 0, friend_answered: false, friends_waiting: 0 };
  it('is empty when free or unknown', () => {
    expect(busyLine(null, 'Ana', 'en')).toBe('');
    expect(busyLine({ ...b, busy: false }, 'Ana', 'en')).toBe('');
  });
  it('names the owner, in both languages', () => {
    expect(busyLine({ ...b, owner_requests: 1 }, 'Ana', 'en')).toBe('Ana is using the model right now — your message will wait in line');
    expect(busyLine({ ...b, owner_requests: 1 }, 'Ana', 'fr')).toBe('Ana utilise le modèle en ce moment — votre message attendra son tour');
    expect(busyLine({ ...b, owner_requests: 1 }, '', 'en')).toMatch(/^The owner is using/);
  });
  it('counts friends', () => {
    expect(busyLine({ ...b, friends_waiting: 1 }, 'Ana', 'en')).toBe('1 friend waiting');
    expect(busyLine({ ...b, friends_waiting: 3 }, 'Ana', 'fr')).toBe('3 amis en attente');
  });
});

describe('wait card text', () => {
  it('titles the line and says why', () => {
    expect(queueTitle(2, 'en')).toBe('In line — 2 ahead of you');
    expect(queueTitle(0, 'fr')).toBe('Vous êtes le prochain');
    expect(queueReason({ ahead: 2, owner_requests: 1 }, 'Ana', 'en')).toBe('Ana is using the model');
    expect(queueReason({ ahead: 1, friend_answered: true }, 'Ana', 'fr')).toBe('Réponse à un autre ami en cours');
    expect(queueReason({ ahead: 1, friends_ahead: 1 }, 'Ana', 'en')).toBe('1 friend before you');
    expect(queueReason({ ahead: 1 }, 'Ana', 'en')).toBe('');
  });
});

describe('stream state', () => {
  it('drops the queue when the phase moves on, keeps it when set with the phase', async () => {
    // the store reads localStorage at creation; this suite runs without a DOM
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} });
    const { useAppStore } = await import('./store');
    const { setStreamState } = useAppStore.getState();
    setStreamState({ phase: 'Waiting', queue: { ahead: 1 } });
    expect(useAppStore.getState().streamState.queue).toEqual({ ahead: 1 });
    setStreamState({ content: 'x' });
    expect(useAppStore.getState().streamState.queue).toEqual({ ahead: 1 });
    setStreamState({ phase: 'Generating...' });
    expect(useAppStore.getState().streamState.queue).toBeNull();
  });
});
