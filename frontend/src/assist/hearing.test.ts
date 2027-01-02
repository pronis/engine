import { describe, expect, it } from 'vitest';
import { createHearing, type Heard } from './hearing';

const limits = { quietMs: 1500, waitMs: 7000, maxMs: 60_000 };
/** Runs [loudness, milliseconds] stretches read every 50 ms; returns the first final answer and when it came. */
function run(stretches: [number, number][], with_ = limits): [Heard, number] {
  const hear = createHearing(with_);
  let now = 1000;
  let last: Heard = 'waiting';
  for (const [rms, ms] of stretches) {
    for (const end = now + ms; now < end; now += 50) {
      last = hear(rms, now);
      if (last === 'done' || last === 'nothing') return [last, now - 1000];
    }
  }
  return [last, now - 1000];
}

describe('when a spoken question is over', () => {
  it('ends after the quiet that follows speech', () => {
    expect(run([[0.003, 1000], [0.1, 1200], [0.003, 5000]])).toEqual(['done', 3650]);
  });
  it('a pause to think, shorter than the quiet, does not end it', () => {
    expect(run([[0.003, 500], [0.1, 800], [0.003, 1200], [0.1, 800], [0.003, 5000]])[1]).toBeGreaterThan(4700);
  });
  it('gives up when nobody speaks, and a click is nobody', () => {
    expect(run([[0.003, 1000], [0.3, 100], [0.003, 9000]])).toEqual(['nothing', 7000]);
  });
  it('a loud room is not a voice, a voice over it is', () => {
    expect(run([[0.03, 9000]])[0]).toBe('nothing');
    expect(run([[0.03, 1000], [0.2, 1000], [0.03, 3000]])[0]).toBe('done');
  });
  it('hears a question already begun when the microphone opens', () => {
    expect(run([[0.15, 1000], [0.003, 3000]])[0]).toBe('done');
  });
  it('sends at the longest length when the sound never stops', () => {
    expect(run([[0.15, 4000]], { ...limits, maxMs: 3000 })).toEqual(['done', 3000]);
  });
});
