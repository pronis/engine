import { describe, expect, it } from 'vitest';
import { ChatError, chatErrorFromBody, chatErrorFromResponse, describeChatError, isOffline, waitingOwnerNote } from './chat-error';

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
    ['402 budget_exhausted', door(402, 'budget_exhausted'), /budget/],
    ['503 box_locked', door(503, 'box_locked'), /starting up or locked/],
    ['502 box_unreachable', door(502, 'box_unreachable'), /not reachable/],
    ['503 box_busy', door(503, 'box_busy'), /busy with another request/],
    ['503 box_key', door(503, 'box_key'), /model is not available/],
    ['413 too_large', door(413, 'too_large'), /too long for the model/],
    ['504 gpu_timeout', door(504, 'gpu_timeout'), /too long to answer/],
    ['504 box_load_timeout', door(504, 'box_load_timeout'), /too long to load/],
    // the engine relays a door refusal as {error: {code, status, message}} before its own text
    ['engine frame, owner_busy', chatErrorFromBody(503, { error: { code: 'owner_busy', status: 503, message: 'Sorry, an error occurred: …' } }), /owner is using/],
    ['engine frame, unreachable', chatErrorFromBody(0, { error: { code: 'unreachable', status: null, message: 'm' } }), /not reachable/],
    ['no_vision', door(400, 'no_vision'), /can’t see pictures/],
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

describe('isOffline', () => {
  const cases: Array<[string, unknown, boolean]> = [
    ['fetch TypeError', new TypeError('Failed to fetch'), true],
    ['engine unreachable frame (the api source polls its 503 health)', door(0, 'unreachable'), true],
    ['HTML 502 from a stopped door', new ChatError(502, '', ''), true],
    ['502 box_unreachable', door(502, 'box_unreachable'), false],
    ['503 owner_busy', door(503, 'owner_busy'), false],
    ['AbortError', new DOMException('aborted', 'AbortError'), false],
    ['plain Error', new Error('x'), false],
  ];
  it.each(cases)('%s', (_n, err, want) => {
    expect(isOffline(err)).toBe(want);
  });
});

describe('waitingOwnerNote', () => {
  it('names the owner in English and French', () => {
    expect(waitingOwnerNote('en', 'Sam')).toBe(
      'Waiting for Sam’s computer. Check that Tailscale is on on this device (unless you signed in on the website); otherwise it may be off or restarting. Messages you send stay on this device and go out when it answers.',
    );
    expect(waitingOwnerNote('fr', 'Sam')).toBe(
      'En attente de l’ordinateur de Sam. Vérifiez que Tailscale est activé sur cet appareil (sauf si vous êtes connecté par le site web) ; sinon il est peut-être éteint ou en train de redémarrer. Les messages que vous envoyez restent sur cet appareil et partent quand il répond.',
    );
  });
  it('falls back without a name', () => {
    expect(waitingOwnerNote('en', '')).toContain('Waiting for the owner’s computer.');
    expect(waitingOwnerNote('fr', ' ')).toContain('En attente de l’ordinateur de l’hôte.');
  });
});
