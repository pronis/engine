import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const allowed = vi.fn(async () => 'ask');
const request = vi.fn(async () => true);
const away = vi.fn(async () => {});
vi.mock('./answer-notify', () => ({
  notifyAllowed: () => allowed(),
  requestNotify: () => request(),
  notifyWhenAway: (...a: unknown[]) => away(...(a as [])),
  previewText: (s: string) => s,
}));
const toast = vi.hoisted(() => Object.assign(vi.fn(), { dismiss: vi.fn() }));
vi.mock('sonner', () => ({ toast }));

import { toolWait, waitNotice } from './wait-notice';

const shown = () => toast.mock.calls.map(([title, o]): Record<string, any> => ({ title, ...o }));

describe('waitNotice', () => {
  beforeEach(() => allowed.mockImplementation(async () => 'ask'));
  afterEach(() => vi.clearAllMocks());

  it('offers a notification once, asks on the click, then says it will come', async () => {
    const w = waitNotice('en');
    await w.start('turn');
    await w.start('turn');
    expect(shown()).toHaveLength(1);
    expect(shown()[0]).toMatchObject({ title: 'You’re in line for the model', duration: Infinity });
    shown()[0].action.onClick({ preventDefault: () => {} });
    await vi.waitFor(() => expect(shown()).toHaveLength(2));
    expect(request).toHaveBeenCalledTimes(1);
    expect(shown()[1].description).toContain('You’ll get a notification');
    expect(shown()[1].action).toBeUndefined();
  });

  it('names what became ready: the picture asked for after the wait in line', async () => {
    const w = waitNotice('fr');
    await w.start('turn');
    await w.start('image');
    expect(w.end('ready', 'voilà')).toBe(true);
    expect(toast.dismiss).toHaveBeenCalled();
    expect(away).toHaveBeenCalledWith('Votre image est prête', 'voilà');
  });

  it('tells a failure, and says nothing for an answer the person stopped', async () => {
    const failed = waitNotice('en');
    await failed.start('video');
    failed.end('failed', '');
    expect(away).toHaveBeenCalledWith('Your video could not be made', 'Open the chat to see why.');
    away.mockClear();
    const stopped = waitNotice('en');
    await stopped.start('video');
    stopped.end('stopped', '');
    expect(away).not.toHaveBeenCalled();
  });

  it('stays quiet where notifications are refused, and for an answer over before the check', async () => {
    allowed.mockImplementation(async () => 'denied');
    await waitNotice('en').start('research');
    allowed.mockImplementation(async () => 'ask');
    const w = waitNotice('en');
    const starting = w.start('image');
    w.end('ready', 'x');
    await starting;
    expect(toast).not.toHaveBeenCalled();
  });

  it('leaves an answer nobody waited for to the usual notice', () => {
    expect(waitNotice('en').end('ready', 'hi')).toBe(false);
    expect(['image_generate', 'video_generate', 'research', 'web_search'].map(toolWait)).toEqual(['image', 'video', 'research', null]);
  });
});
