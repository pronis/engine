import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkHealth, healthState } from './api';

describe('checkHealth on the phone build', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('probes only the server base, so the app origin cannot answer for it', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    vi.stubEnv('VITE_API_URL', 'https://door.example/');
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    vi.stubGlobal('fetch', fetchMock);

    expect(await checkHealth()).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('https://door.example/health');
  });

  it('reads ok from the base health answer', async () => {
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    expect(await checkHealth()).toBe(true);
  });
});

describe('healthState', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.doUnmock('@tauri-apps/api/core');
  });

  it('browser: a 503 from /health is model-down, not down', async () => {
    vi.stubEnv('VITE_API_URL', 'http://engine.test');
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 503 });
    vi.stubGlobal('fetch', fetchMock);
    expect(await healthState()).toBe('model-down');
    expect(await checkHealth()).toBe(false);
  });

  it('browser: a 500 or a refused connection is down', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 500 }));
    expect(await healthState()).toBe('down');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('x')));
    expect(await healthState()).toBe('down');
  });

  it('tauri: the HTTP 503 rejection is model-down, Connection failed is down', async () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    const invoke = vi.fn().mockRejectedValue('HTTP 503');
    vi.doMock('@tauri-apps/api/core', () => ({ invoke }));
    vi.resetModules();
    const api = await import('./api');
    expect(await api.healthState()).toBe('model-down');
    invoke.mockRejectedValue('Connection failed: refused');
    expect(await api.healthState()).toBe('down');
    invoke.mockResolvedValue({});
    expect(await api.healthState()).toBe('ok');
  });
});
