import { describe, expect, it, vi } from 'vitest';
import { driveWake, wakeLine, wakeRecorder } from './useWake';

function fakeModule() {
  const wake = { arm: vi.fn(async () => {}), disarm: vi.fn(), release: vi.fn(), setQuiet: vi.fn() };
  const createWake = vi.fn(() => wake);
  return { wake, createWake, load: () => Promise.resolve({ createWake } as never) };
}
const opts = { quietS: 4, onWake: () => true, onQuiet: () => {}, report: vi.fn() };
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('driveWake', () => {
  it('loads, sets the quiet and arms', async () => {
    const m = fakeModule();
    driveWake(m.load, opts);
    await flush();
    expect(m.wake.setQuiet).toHaveBeenCalledWith(4);
    expect(m.wake.arm).toHaveBeenCalledTimes(1);
  });
  it('stop disarms, and a stop before the load finishes never arms', async () => {
    const m = fakeModule();
    const d = driveWake(m.load, opts);
    await flush();
    d.stop();
    expect(m.wake.disarm).toHaveBeenCalledTimes(1);
    const early = fakeModule();
    driveWake(early.load, opts).stop();
    await flush();
    expect(early.wake.arm).not.toHaveBeenCalled();
  });
  it('shows a failed load instead of swallowing it', async () => {
    const report = vi.fn();
    driveWake(() => Promise.reject(new Error('wasm failed')), { ...opts, report });
    await flush();
    expect(report).toHaveBeenCalledWith('error', 'Wake word: wasm failed');
  });
});

describe('wakeRecorder', () => {
  const make = (canStart = true) => {
    const r = { canStart: vi.fn(() => canStart), start: vi.fn(), stop: vi.fn() };
    return { r, w: wakeRecorder(r) };
  };
  it('a wake starts the recording and quiet stops it once', () => {
    const { r, w } = make();
    expect(w.onWake()).toBe(true);
    expect(r.start).toHaveBeenCalledTimes(1);
    w.onQuiet();
    w.onQuiet();
    expect(r.stop).toHaveBeenCalledTimes(1);
  });
  it('declines a wake while recording', () => {
    const { r, w } = make(false);
    expect(w.onWake()).toBe(false);
    expect(r.start).not.toHaveBeenCalled();
  });
  it('quiet never stops a recording a press started', () => {
    const { r, w } = make();
    w.onQuiet();
    expect(r.stop).not.toHaveBeenCalled();
  });
  it('quiet after a hand stop does nothing', () => {
    const { r, w } = make();
    w.onWake();
    w.ended();
    w.onQuiet();
    expect(r.stop).not.toHaveBeenCalled();
  });
});

describe('wakeLine', () => {
  it('names an error', () => {
    expect(wakeLine({ state: 'error', detail: 'No microphone' })).toBe('No microphone');
    expect(wakeLine({ state: 'armed', detail: '' })).toMatch(/Listening for/);
  });
});
