// The owner asked (2026-12-09) for his own app to open on Talk, on the last talk; a friend's app
// keeps opening on its chat.
import { describe, expect, it } from 'vitest';
import { startPath } from './start-route';

describe('startPath', () => {
  it('opens the owner build on Talk', () => {
    expect(startPath(true, '/')).toBe('/talk');
  });
  it('leaves a guest or desktop build on its chat', () => {
    expect(startPath(false, '/')).toBeNull();
  });
  it('never moves a start on another page (a notification or a link opened there)', () => {
    expect(startPath(true, '/settings')).toBeNull();
    expect(startPath(true, '/talk')).toBeNull();
  });
});
