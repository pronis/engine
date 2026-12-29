import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import type { SourceStatus } from '../../lib/sources';

const statuses: SourceStatus[] = [];
vi.mock('../../lib/sources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/sources')>()),
  useSource: (id: string) => statuses.find((s) => s.id === id) ?? { id, label: id, state: 'ok', since: 0 },
  useSourceRegistry: () => statuses,
}));

const storeState: Record<string, unknown> = { streamState: { isStreaming: false } };
vi.mock('../../lib/store', () => ({
  useAppStore: (selector: (s: Record<string, unknown>) => unknown) => selector(storeState),
}));

import { AvatarOrb, nextFrameIn } from './AvatarOrb';
import { avatarStateFrom, reportListening, reportSpeaking } from './useAvatarState';
import type { AvatarInputs, AvatarState } from './useAvatarState';

const none: AvatarInputs = { apiOffline: false, anyOffline: false, speaking: false, listening: false, thinking: false };
const all: AvatarInputs = { apiOffline: true, anyOffline: true, speaking: true, listening: true, thinking: true };

describe('avatarStateFrom', () => {
  it.each<[Partial<AvatarInputs>, AvatarState]>([
    [{}, 'idle'],
    [{ thinking: true }, 'thinking'],
    [{ listening: true }, 'listening'],
    [{ speaking: true }, 'speaking'],
    [{ anyOffline: true }, 'warning'],
    [{ apiOffline: true, anyOffline: true }, 'offline'],
  ])('%o → %s', (inputs, expected) => {
    expect(avatarStateFrom({ ...none, ...inputs })).toBe(expected);
  });

  it('priority: offline > warning > speaking > listening > thinking > idle', () => {
    const order: (keyof AvatarInputs)[] = ['apiOffline', 'anyOffline', 'speaking', 'listening', 'thinking'];
    const expected: AvatarState[] = ['offline', 'warning', 'speaking', 'listening', 'thinking', 'idle'];
    let inputs = { ...all };
    order.forEach((key, i) => {
      expect(avatarStateFrom(inputs)).toBe(expected[i]);
      inputs = { ...inputs, [key]: false };
    });
    expect(avatarStateFrom(inputs)).toBe('idle');
  });
});

describe('nextFrameIn', () => {
  it.each(['idle', 'warning'] as const)('%s lasts for hours, so it draws only while the eyes blink', (state) => {
    let draws = 0;
    for (let t = 0; t < 55000; t += nextFrameIn(state, t)!) draws++;
    expect(draws).toBeGreaterThan(100); // ten blinks, each drawn smoothly
    expect(draws).toBeLessThan(260); // 1100 if it drew all the time
  });
  it('never waits zero, which would spin', () => {
    for (let t = 0; t < 11000; t += 1) expect(nextFrameIn('idle', t)).toBeGreaterThan(0);
  });
  it('moves while something happens and stops when offline', () => {
    for (const s of ['listening', 'thinking', 'speaking'] as const) expect(nextFrameIn(s, 0)).toBe(50);
    expect(nextFrameIn('offline', 0)).toBeNull();
  });
});

const render = (size: 'small' | 'large') => renderToStaticMarkup(<MemoryRouter><AvatarOrb size={size} /></MemoryRouter>);
const setSources = (...s: Array<Pick<SourceStatus, 'id' | 'state'>>) => {
  statuses.length = 0;
  s.forEach((x) => statuses.push({ id: x.id, label: x.id, state: x.state, since: 0 }));
};

describe('AvatarOrb', () => {
  it('offline: ring carries data-avatar-state and the label, small and large', () => {
    setSources({ id: 'api', state: 'offline' }, { id: 'approvals', state: 'offline' });
    for (const size of ['small', 'large'] as const) {
      const html = render(size);
      expect(html).toContain('data-avatar-ring');
      expect(html).toContain('data-avatar-state="offline"');
      expect(html).toContain(`data-avatar-size="${size}"`);
      expect(html).toContain('Offline');
      expect(html).toContain('<canvas');
    }
  });

  it('warning when a source other than api is offline; absent is not warning', () => {
    setSources({ id: 'api', state: 'ok' }, { id: 'gateway', state: 'offline' });
    expect(render('large')).toContain('data-avatar-state="warning"');
    setSources({ id: 'api', state: 'ok' }, { id: 'gateway', state: 'absent' });
    expect(render('large')).toContain('data-avatar-state="idle"');
  });

  it('thinking from the stream, speaking and listening from the reported signals', () => {
    setSources({ id: 'api', state: 'ok' });
    storeState.streamState = { isStreaming: true };
    expect(render('large')).toContain('data-avatar-state="thinking"');
    reportListening(true);
    expect(render('large')).toContain('data-avatar-state="listening"');
    reportSpeaking(true);
    expect(render('large')).toContain('data-avatar-state="speaking"');
    reportSpeaking(false);
    reportListening(false);
    storeState.streamState = { isStreaming: false };
    expect(render('large')).toContain('data-avatar-state="idle"');
  });
});
