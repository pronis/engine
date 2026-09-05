import { describe, expect, it } from 'vitest';
import { UNRESOLVED, atPath, bind, segments } from './bind';

const model = { cpu: { percent: 42 }, procs: [{ name: 'alex' }, { name: 'sam' }], 'a/b': { '~': 'tilde' } };

describe('a2ui bind', () => {
  it('an absolute path reads the model, through objects and array indexes', () => {
    expect(bind({ path: '/cpu/percent' }, { model })).toBe(42);
    expect(bind({ path: '/procs/1/name' }, { model })).toBe('sam');
    expect(atPath(model, '')).toBe(model);
    expect(atPath(model, '/a~1b/~0')).toBe('tilde');
    expect(segments('/a/b')).toEqual(['a', 'b']);
    expect(segments('name')).toEqual(['name']);
  });

  it('a relative path reads the enclosing each item, and the model stays reachable', () => {
    const scope = { model, item: model.procs[0] };
    expect(bind({ path: 'name' }, scope)).toBe('alex');
    expect(bind({ path: '/cpu/percent' }, scope)).toBe(42);
    expect(bind({ path: 'name' }, { model })).toBe(UNRESOLVED);
  });

  it('a missing key is the placeholder value, not a throw', () => {
    expect(bind({ path: '/cpu/temp' }, { model })).toBe(UNRESOLVED);
    expect(bind({ path: '/procs/2/name' }, { model })).toBe(UNRESOLVED);
    expect(bind({ path: '/procs/x' }, { model })).toBe(UNRESOLVED);
    expect(bind({ path: '/cpu/constructor' }, { model })).toBe(UNRESOLVED);
    expect(bind({ path: '/x' }, {})).toBe(UNRESOLVED);
    expect(bind({ path: 7 }, { model })).toBe(UNRESOLVED);
  });

  it('a path into a non-object is the placeholder value, not a throw', () => {
    expect(bind({ path: '/cpu/percent/x' }, { model })).toBe(UNRESOLVED);
    expect(atPath(null, '/a')).toBe(UNRESOLVED);
    expect(atPath('text', '/length')).toBe(UNRESOLVED);
    expect(bind({ path: 'name' }, { item: 3 })).toBe(UNRESOLVED);
  });

  it('anything that is not a binding passes through untouched', () => {
    for (const v of ['plain', 5, false, null, undefined, [1], { label: 'x' }]) expect(bind(v, { model })).toBe(v);
  });
});
