import { describe, expect, it } from 'vitest';
import { navigateFallbackDenylist } from './sw-denylist';

const denied = (p: string) => navigateFallbackDenylist.some((r) => r.test(p));

describe('service worker navigation denylist', () => {
  it('leaves sign-in and door paths to the server', () => {
    for (const p of ['/oauth2/start?rd=/', '/oauth2/callback?state=x&code=y', '/oauth2/sign_out?rd=/', '/agent/v1/models', '/reviews', '/queue']) {
      expect(denied(p), p).toBe(true);
    }
  });
  it('still answers app routes from the cache', () => {
    for (const p of ['/', '/settings', '/chat']) expect(denied(p), p).toBe(false);
  });
});
