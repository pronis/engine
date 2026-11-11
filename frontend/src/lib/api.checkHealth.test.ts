import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkHealth } from './api';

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
