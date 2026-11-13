import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => ({
  checkHealth: vi.fn(),
  healthState: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  fetchSavings: vi.fn(),
  fetchSpeechHealth: vi.fn(),
}));
vi.mock('./useAgentEvents', () => ({ buildWsUrl: vi.fn(), buildWsProtocols: vi.fn() }));

import { STARTING_MAX_MS, SOURCES, createSourceRegistry, durationSince, loadWhenOk } from './sources';
import type { ProbeResult } from './sources';
import { MODEL_DOWN } from './chat-error';
import { healthState } from './api';

const flush = () => vi.advanceTimersByTimeAsync(0);

describe('source registry', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('drives one source through ok → offline → ok, keeping the error verbatim', async () => {
    let next: () => Promise<ProbeResult> = async () => ({ state: 'ok' });
    const probe = vi.fn(() => next());
    let clock = 1000;
    const reg = createSourceRegistry([{ id: 'x', label: 'X', probe, intervalMs: 100, fix: '/settings' }], () => clock);
    const seen: string[] = [];
    reg.subscribe('x', () => seen.push(reg.get('x').state));

    await vi.advanceTimersByTimeAsync(0);
    expect(reg.get('x')).toMatchObject({ state: 'ok', since: 1000, fix: '/settings' });

    clock = 2000;
    next = async () => {
      throw new Error('connect ECONNREFUSED 127.0.0.1:8000');
    };
    await vi.advanceTimersByTimeAsync(100);
    expect(reg.get('x')).toMatchObject({
      state: 'offline',
      since: 2000,
      detail: 'connect ECONNREFUSED 127.0.0.1:8000',
    });

    clock = 3000;
    next = async () => ({ state: 'ok' });
    await vi.advanceTimersByTimeAsync(100);
    expect(reg.get('x')).toMatchObject({ state: 'ok', since: 3000 });
    expect(reg.get('x').detail).toBeUndefined();
    expect(seen).toEqual(['ok', 'offline', 'ok']);
  });

  it('reports starting, not offline, until the engine has answered once', async () => {
    let apiUp = false;
    const down = async (): Promise<ProbeResult> => {
      throw new Error('Load failed');
    };
    let clock = 0;
    const reg = createSourceRegistry(
      [
        { id: 'api', label: 'API', intervalMs: 100, probe: async () => (apiUp ? { state: 'ok' } : { state: 'offline', detail: 'unreachable' }) },
        { id: 'speech', label: 'Speech', intervalMs: 100000, probe: async () => (apiUp ? { state: 'ok' } : down()) },
      ],
      () => clock,
    );
    reg.subscribeAll(() => {});
    await flush();
    expect(reg.get('api').state).toBe('starting');
    expect(reg.get('speech')).toMatchObject({ state: 'starting', detail: 'Load failed' });

    apiUp = true;
    await vi.advanceTimersByTimeAsync(100);
    // speech was re-asked when the engine answered, long before its own 100 s tick
    expect(reg.get('speech').state).toBe('ok');

    apiUp = false;
    await vi.advanceTimersByTimeAsync(100);
    expect(reg.get('api').state).toBe('offline');
  });

  it('a 503 from the engine is offline at once and ends starting for the other sources', async () => {
    const reg = createSourceRegistry(
      [
        { id: 'api', label: 'API', intervalMs: 100000, probe: async () => ({ state: 'offline', detail: MODEL_DOWN }) },
        { id: 'speech', label: 'Speech', intervalMs: 100000, probe: async () => { throw new Error('Load failed'); } },
      ],
      () => 0,
    );
    reg.subscribeAll(() => {});
    await flush();
    expect(reg.get('api')).toMatchObject({ state: 'offline', detail: MODEL_DOWN });
    expect(reg.get('speech')).toMatchObject({ state: 'offline', detail: 'Load failed' });
  });

  it('the api source maps the health three-way to ok, MODEL_DOWN and unreachable', async () => {
    const api = SOURCES.find((s) => s.id === 'api')!;
    vi.mocked(healthState).mockResolvedValueOnce('ok');
    expect(await api.probe()).toEqual({ state: 'ok' });
    vi.mocked(healthState).mockResolvedValueOnce('model-down');
    expect(await api.probe()).toEqual({ state: 'offline', detail: MODEL_DOWN });
    vi.mocked(healthState).mockResolvedValueOnce('down');
    expect(await api.probe()).toEqual({ state: 'offline', detail: 'unreachable' });
  });

  it('stops calling it starting after the cap when the engine never answers', async () => {
    let clock = 0;
    const reg = createSourceRegistry(
      [{ id: 'api', label: 'API', intervalMs: 100, probe: async () => ({ state: 'offline', detail: 'unreachable' }) }],
      () => clock,
    );
    reg.subscribe('api', () => {});
    await flush();
    expect(reg.get('api').state).toBe('starting');
    clock = STARTING_MAX_MS + 1;
    await vi.advanceTimersByTimeAsync(100);
    expect(reg.get('api').state).toBe('offline');
  });

  it('shares a single interval between two subscribers and stops with the last', async () => {
    const probe = vi.fn(async (): Promise<ProbeResult> => ({ state: 'empty' }));
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval');
    const reg = createSourceRegistry([{ id: 'x', label: 'X', probe, intervalMs: 100 }]);

    const a = vi.fn();
    const b = vi.fn();
    const unsubA = reg.subscribe('x', a);
    const unsubB = reg.subscribe('x', b);
    await flush();
    expect(setIntervalSpy).toHaveBeenCalledTimes(1);
    expect(probe).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(300);
    expect(probe).toHaveBeenCalledTimes(4);
    expect(setIntervalSpy).toHaveBeenCalledTimes(1);

    unsubA();
    await vi.advanceTimersByTimeAsync(100);
    expect(probe).toHaveBeenCalledTimes(5);

    unsubB();
    await vi.advanceTimersByTimeAsync(300);
    expect(probe).toHaveBeenCalledTimes(5);
  });

  it('reports absent, not offline, when configured() is false', async () => {
    const probe = vi.fn(async (): Promise<ProbeResult> => ({ state: 'ok' }));
    const reg = createSourceRegistry([
      { id: 'g', label: 'Gateway', probe, configured: () => false, needs: 'VITE_AGUI_URL' },
    ]);
    reg.subscribeAll(() => {});
    await flush();
    expect(reg.get('g')).toMatchObject({ state: 'absent', detail: 'VITE_AGUI_URL' });
    expect(probe).not.toHaveBeenCalled();
    expect(reg.getAll().map((s) => s.id)).toEqual(['g']);
  });

  it('ships the six baseline sources with gateway absent by default', () => {
    expect(SOURCES.map((s) => s.id)).toEqual(['api', 'agents-ws', 'approvals', 'speech', 'savings', 'gateway']);
    expect(SOURCES.find((s) => s.id === 'gateway')?.configured?.()).toBe(false);
  });

  it('answers an unregistered id with one stable absent status, so a hook on it never loops', () => {
    const reg = createSourceRegistry([]);
    const first = reg.get('page-system');
    expect(first).toMatchObject({ state: 'absent', detail: 'No source registered as "page-system"' });
    expect(reg.get('page-system')).toBe(first);
    expect(reg.subscribe('page-system', () => {})).toBeTypeOf('function');
  });

  it('formats downtime', () => {
    expect(durationSince(0, 12000)).toBe('12s');
    expect(durationSince(0, 3 * 60000)).toBe('3m');
    expect(durationSince(0, 2 * 3600000)).toBe('2h');
  });
});

describe('loadWhenOk', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('waits for the engine to answer, then loads once', async () => {
    let next: ProbeResult = { state: 'offline', detail: 'unreachable' };
    const reg = createSourceRegistry([{ id: 'api', label: 'API', probe: async () => next, intervalMs: 100 }]);
    const load = vi.fn(async () => {});
    const stop = loadWhenOk(reg, 'api', load);

    await vi.advanceTimersByTimeAsync(250);
    expect(reg.get('api').state).toBe('starting');
    expect(load).not.toHaveBeenCalled();

    next = { state: 'ok' };
    await vi.advanceTimersByTimeAsync(100);
    expect(load).toHaveBeenCalledTimes(1);

    next = { state: 'offline', detail: 'unreachable' };
    await vi.advanceTimersByTimeAsync(100);
    next = { state: 'ok' };
    await vi.advanceTimersByTimeAsync(100);
    expect(load).toHaveBeenCalledTimes(1);
    stop();
  });

  it('tries again on the next ok when a load fails', async () => {
    let next: ProbeResult = { state: 'ok' };
    const reg = createSourceRegistry([{ id: 'api', label: 'API', probe: async () => next, intervalMs: 100 }]);
    const load = vi.fn().mockRejectedValueOnce(new Error('503')).mockResolvedValue(undefined);
    const stop = loadWhenOk(reg, 'api', load);

    await flush();
    expect(load).toHaveBeenCalledTimes(1);
    next = { state: 'offline', detail: 'unreachable' };
    await vi.advanceTimersByTimeAsync(100);
    next = { state: 'ok' };
    await vi.advanceTimersByTimeAsync(100);
    expect(load).toHaveBeenCalledTimes(2);
    stop();
  });
});
