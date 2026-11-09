import { afterEach, describe, expect, it, vi } from 'vitest';
import { isTauri } from './api';

describe('isTauri with VITE_REMOTE_AGENT', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('is true inside a Tauri webview without the flag', () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    expect(isTauri()).toBe(true);
  });

  it('is false with the flag even though __TAURI_INTERNALS__ is present', () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    expect(isTauri()).toBe(false);
  });
});
