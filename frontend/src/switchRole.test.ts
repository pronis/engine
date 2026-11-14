import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// The phone build grows every button to 44 px except role="switch" (index.css); a drawn switch
// without the role turned into a thick pill on the phone (2026-11-14).
const src = join(__dirname);
const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? files(p) : p.endsWith('.tsx') && !p.includes('.test.') ? [p] : [];
  });

describe('drawn switches', () => {
  const opens = files(src).flatMap((f) => {
    const text = readFileSync(f, 'utf8');
    return [...text.matchAll(/<button\b(?:(?!<\/?button\b)[\s\S])*?className="relative w-11 h-6 rounded-full/gs)].map((m) => ({ f, tag: m[0] }));
  });

  it('are found', () => expect(opens.length).toBeGreaterThanOrEqual(7));

  it.each(opens.map((o) => [o.f.slice(src.length + 1), o.tag]))('%s carries role="switch"', (_f, tag) => {
    expect(tag).toContain('role="switch"');
  });
});
