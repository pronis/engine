import { describe, expect, it } from 'vitest';
import { nextStretch } from './speaker';

describe('what is read aloud next', () => {
  it('starts with the first whole sentence, once it is whole', () => {
    expect(nextStretch('You have two', 0, true, false)).toBeNull();
    expect(nextStretch('You have two things. At ten', 0, true, false)).toEqual({ say: 'You have two things. ', to: 21 });
  });
  it('a short opener is not said alone', () => {
    expect(nextStretch('Yes. ', 0, true, false)).toBeNull();
    expect(nextStretch('Yes. That works for both. And', 0, true, false)?.say).toBe('Yes. That works for both. ');
  });
  it('then takes every whole sentence written meanwhile, and the rest at the end', () => {
    const text = 'One is here. Two is here. Three is here. Fou';
    expect(nextStretch(text, 13, false, false)?.say).toBe('Two is here. Three is here. ');
    expect(nextStretch(text, 41, false, false)).toBeNull();
    expect(nextStretch(text, 41, false, true)).toEqual({ say: 'Fou', to: text.length });
    expect(nextStretch(text, text.length, false, true)).toBeNull();
  });
  it('a number with a point is one number', () => {
    expect(nextStretch('It costs 12.50 euros today', 0, true, false)).toBeNull();
  });
  it('a language without spaces between its sentences is split too', () => {
    expect(nextStretch('今日は会議が二つあります。最初は十時', 0, true, false)?.say).toBe('今日は会議が二つあります。');
  });
  it('never stops inside a code block still being written', () => {
    expect(nextStretch('```\nrun this. now\n', 0, false, false)).toBeNull();
  });
  it('a long answer goes out in parts under the limit', () => {
    const text = 'This sentence is said in full. '.repeat(60);
    let at = 0, parts = 0;
    for (let n = nextStretch(text, at, false, true); n; n = nextStretch(text, at, false, true)) {
      expect(n.say.length).toBeLessThanOrEqual(700);
      at = n.to; parts++;
    }
    expect(at).toBeGreaterThanOrEqual(text.trimEnd().length);
    expect(parts).toBe(3);
  });
});
