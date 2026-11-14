import { describe, expect, it } from 'vitest';

// The phone build grows every button to 44 px except role="switch" (index.css); a drawn switch
// without the role turned into a thick pill on the phone (2026-11-14).
const sources = import.meta.glob(['./**/*.tsx', '!./**/*.test.tsx'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;

describe('drawn switches', () => {
  const opens = Object.entries(sources).flatMap(([f, text]) => {
    return [...text.matchAll(/<button\b(?:(?!<\/?button\b)[\s\S])*?className="relative w-11 h-6 rounded-full/gs)].map((m) => ({ f, tag: m[0] }));
  });

  it('are found', () => expect(opens.length).toBeGreaterThanOrEqual(7));

  it.each(opens.map((o) => [o.f, o.tag]))('%s carries role="switch"', (_f, tag) => {
    expect(tag).toContain('role="switch"');
  });
});
