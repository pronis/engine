import { describe, expect, it } from 'vitest';
import { createHearing, type Heard } from './hearing';

const limits = { quietMs: 1500, waitMs: 7000, maxMs: 60_000 };
/** Runs [voice, milliseconds] stretches read every 50 ms; returns the first final answer and when it came. */
function run(stretches: [boolean | null, number][], with_ = limits): [Heard, number] {
  const hear = createHearing(with_);
  let now = 1000;
  let last: Heard = 'waiting';
  for (const [voice, ms] of stretches) {
    for (const end = now + ms; now < end; now += 50) {
      last = hear(voice, now);
      if (last === 'done' || last === 'nothing') return [last, now - 1000];
    }
  }
  return [last, now - 1000];
}

describe('when a spoken question is over', () => {
  it('ends after the quiet that follows speech', () => {
    expect(run([[false, 1000], [true, 1200], [false, 5000]])).toEqual(['done', 3650]);
  });
  it('a pause to think, shorter than the quiet, does not end it', () => {
    expect(run([[false, 500], [true, 800], [false, 1200], [true, 800], [false, 5000]])).toEqual(['done', 4750]);
  });
  it('gives up when nobody speaks, and a cough is nobody', () => {
    expect(run([[false, 1000], [true, 100], [false, 9000]])).toEqual(['nothing', 7000]);
  });
  it('hears a question already begun when the microphone opens', () => {
    expect(run([[true, 1000], [false, 3000]])).toEqual(['done', 2450]);
  });
  it('sends at the longest length when the voice never stops', () => {
    expect(run([[true, 4000]], { ...limits, maxMs: 3000 })).toEqual(['done', 3000]);
  });
  it('without a detector only the longest length ends it', () => {
    expect(run([[false, 500], [null, 20_000]])[0]).toBe('speaking');
    expect(run([[null, 4000]], { ...limits, maxMs: 3000 })).toEqual(['done', 3000]);
  });
});
