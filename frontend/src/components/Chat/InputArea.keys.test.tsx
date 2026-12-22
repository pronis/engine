import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/sources', () => ({
  registry: { get: vi.fn(), refresh: vi.fn() },
  useSource: vi.fn(),
}));

vi.hoisted(() => {
  // the store reads localStorage at import; this suite runs in node
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import { SEND_BUTTON_CLASS, sendsOnEnter } from './InputArea';

const key = (over: Partial<{ key: string; shiftKey: boolean; isComposing: boolean }> = {}) => ({
  key: 'Enter',
  shiftKey: false,
  nativeEvent: { isComposing: over.isComposing ?? false },
  ...over,
});
const device = (touchOnly: boolean) =>
  vi.stubGlobal('window', {
    matchMedia: (q: string) => ({ matches: touchOnly && q === '(hover: none) and (pointer: coarse)' }),
  });

describe('Enter in the composer on the website build (VITE_REMOTE_AGENT set)', () => {
  beforeEach(() => vi.stubEnv('VITE_REMOTE_AGENT', '1'));
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('sends on a device with a hover-capable pointer', () => {
    device(false);
    expect(sendsOnEnter(key())).toBe(true);
  });
  it('does not send on Shift+Enter', () => {
    device(false);
    expect(sendsOnEnter(key({ shiftKey: true }))).toBe(false);
  });
  it('stays a newline on a touch-only device', () => {
    device(true);
    expect(sendsOnEnter(key())).toBe(false);
  });
  it('does not send while an IME composition is open', () => {
    device(false);
    expect(sendsOnEnter(key({ isComposing: true }))).toBe(false);
  });
  it('ignores other keys', () => {
    device(false);
    expect(sendsOnEnter(key({ key: 'a' }))).toBe(false);
  });
});

describe('send button', () => {
  it('is a flex centring container, so the icon sits in the middle of the round button', () => {
    expect(SEND_BUTTON_CLASS.split(' ')).toEqual(expect.arrayContaining(['flex', 'items-center', 'justify-center']));
  });
});
