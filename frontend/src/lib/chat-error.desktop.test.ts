import { describe, expect, it } from 'vitest';
import { describeChatError, unreachableOutcome } from './chat-error';

describe('a failed fetch in the desktop app', () => {
  const err = new TypeError('Failed to fetch');
  it('names the app’s own engine, never the owner’s computer', () => {
    const en = describeChatError(err, 'en', false, true);
    expect(en).toMatch(/engine/i);
    expect(en).not.toMatch(/owner/i);
    expect(describeChatError(err, 'fr', false, true)).not.toMatch(/hôte/);
  });
  it('keeps the guest wording on the website and phone', () => {
    expect(describeChatError(err, 'en', true, false)).toContain('owner’s computer may be restarting');
    expect(describeChatError(err, 'en', false, false)).toContain('owner’s computer may be restarting');
  });
});

describe('what an unreachable server does to a send', () => {
  it('queues a message that never got an answer, and interrupts one the server had begun', () => {
    expect(unreachableOutcome(false, false)).toBe('queue');
    expect(unreachableOutcome(true, false)).toBe('interrupt');
    expect(unreachableOutcome(true, true)).toBe('interrupt');
    expect(unreachableOutcome(false, true)).toBe('error');
  });
});
