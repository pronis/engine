import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/sources', () => ({
  registry: { get: vi.fn(), refresh: vi.fn() },
  useSource: vi.fn(),
}));
vi.mock('../../lib/guest', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/guest')>()),
  getGuestMode: vi.fn(() => true),
  phoneBuild: vi.fn(() => false),
}));

vi.hoisted(() => {
  // the store reads localStorage at import; this suite runs in node
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import { offlineKnown } from './InputArea';
import { registry } from '../../lib/sources';
import { MODEL_DOWN } from '../../lib/chat-error';

const api = (state: string, detail?: string) =>
  vi.mocked(registry.get).mockReturnValue({ id: 'api', label: 'API', state, since: 1, detail } as never);

describe('offlineKnown', () => {
  afterEach(() => vi.clearAllMocks());

  it('is true on MODEL_DOWN though the engine never read ok', () => {
    api('offline', MODEL_DOWN);
    expect(offlineKnown(false)).toBe(true);
  });
  it('stays false for a plain unreachable engine that never answered (a boot)', () => {
    api('offline', 'unreachable');
    expect(offlineKnown(false)).toBe(false);
    expect(offlineKnown(true)).toBe(true);
  });
  it('is false when the api is ok', () => {
    api('ok');
    expect(offlineKnown(true)).toBe(false);
  });
});
