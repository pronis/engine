import { describe, expect, it } from 'vitest';
import { ChatError, chatErrorFromBody, chatErrorFromResponse, describeChatError } from './chat-error';

const door = (status: number, code: string, message = 'x') =>
  chatErrorFromBody(status, { error: { message, type: code, code } });

describe('describeChatError', () => {
  const cases: Array<[string, ChatError, RegExp]> = [
    ['401 unauthenticated', door(401, 'unauthenticated'), /signed out/],
    ['403 not_a_guest', door(403, 'not_a_guest'), /guest list/],
    ['403 model_not_shared', door(403, 'model_not_shared'), /model is not available/],
    ['403 sharing_off 503', door(503, 'sharing_off'), /not sharing/],
    ['429 daily_cap', door(429, 'daily_cap'), /daily limit/],
    ['429 busy', door(429, 'busy'), /Too many requests/],
    ['503 owner_priority (type only)', chatErrorFromBody(503, { error: { message: 'the owner needs the model now; retry shortly', type: 'owner_priority' } }), /owner is using the model/],
    ['503 queue_timeout', door(503, 'queue_timeout'), /busy too long/],
    ['mid-stream frame', chatErrorFromBody(0, { error: { message: 'm', type: 'owner_priority' } }), /owner is using/],
    ['no code, 401', new ChatError(401, '', ''), /signed out/],
    ['no code, 500', new ChatError(500, '', ''), /error 500/],
  ];
  it.each(cases)('%s', (_n, err, re) => {
    expect(describeChatError(err, 'en')).toMatch(re);
  });

  it('keeps the raw detail out of a known code', () => {
    expect(describeChatError(door(429, 'daily_cap', 'daily token cap reached'), 'en')).not.toMatch(/token cap/);
  });

  it('shows the door message for a code it does not know, but not html', () => {
    expect(describeChatError(door(502, 'upstream', 'model server unreachable'), 'en')).toBe('model server unreachable');
    expect(describeChatError(new ChatError(502, '', '<html>bad gateway</html>'), 'en')).toMatch(/not reachable/);
  });

  it('a fetch TypeError means the door is unreachable', () => {
    expect(describeChatError(new TypeError('Failed to fetch'), 'en')).toMatch(/not reachable.*Try again in a minute/);
  });

  it('answers in French', () => {
    expect(describeChatError(door(429, 'daily_cap'), 'fr')).toBe('Votre limite quotidienne est atteinte. Elle revient demain.');
    expect(describeChatError(new TypeError('Failed to fetch'), 'fr')).toMatch(/injoignable/);
    expect(describeChatError(door(503, 'owner_priority'), 'fr')).toMatch(/hôte utilise/);
  });

  it('leaves other errors as they are', () => {
    expect(describeChatError(new Error('boom'), 'en')).toBe('boom');
  });

  it('reads a refused response body, tolerating a non-JSON one', async () => {
    const ok = await chatErrorFromResponse(
      new Response(JSON.stringify({ error: { message: 'm', type: 'daily_cap', code: 'daily_cap' } }), { status: 429 }),
    );
    expect([ok.status, ok.code, ok.message]).toEqual([429, 'daily_cap', 'Chat request failed: 429']);
    const bad = await chatErrorFromResponse(new Response('<html>', { status: 502 }));
    expect([bad.status, bad.code]).toEqual([502, '']);
  });
});
