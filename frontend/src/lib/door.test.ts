import { afterEach, describe, expect, it, vi } from 'vitest';
import cases from './doorCases.json';
import {
  SIGN_IN_NEEDED, SIGNED_OUT, challengeFor, checkDoor, clearDoorToken, desktopDoorToken, doorAuth, doorModel, doorToken, engineUrl,
  finishLink, forgetDesktopDoorToken, handleSignedOut, isSiteDoor, leaveDoor, linkUrl, needsSignIn, normalizeDoor, parseLinkReturn,
  randomToken, beginLink, doorTokenFor, linkPending, saveDoor, saveDoorToken, savedDoor, signOutDoor,
} from './door';

const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
});

afterEach(() => {
  forgetDesktopDoorToken();
  store.clear();
  vi.unstubAllEnvs();
});

describe('normalizeDoor', () => {
  it('keeps the origin of an https address and drops what a person pastes after it', () => {
    expect(normalizeDoor(' https://friend-box.example:18710/ ')).toBe('https://friend-box.example:18710');
    expect(normalizeDoor('https://friend-box.example:18710/agent')).toBe('https://friend-box.example:18710');
    expect(normalizeDoor('https://friend-box.example:18710/v1')).toBe('https://friend-box.example:18710');
  });
  it('refuses anything else', () => {
    for (const bad of ['', 'friend-box.example', 'http://friend-box.example:18710', 'https://friend-box.example/a/b', 'ftp://x']) {
      expect(normalizeDoor(bad)).toBeNull();
    }
  });
});

describe('engineUrl', () => {
  it('is the build\'s own address when one is compiled in, whatever is saved', () => {
    vi.stubEnv('VITE_API_URL', 'https://baked.example:1/agent');
    saveDoor('https://friend-box.example:18710');
    expect(engineUrl()).toBe('https://baked.example:1/agent');
  });
  it('is the saved door with /agent when none is compiled in, and empty before the first choice', () => {
    vi.stubEnv('VITE_API_URL', '');
    expect(engineUrl()).toBe('');
    saveDoor('https://friend-box.example:18710');
    expect(savedDoor()).toBe('https://friend-box.example:18710');
    expect(engineUrl()).toBe('https://friend-box.example:18710/agent');
  });
});

describe('checkDoor', () => {
  const door = 'https://friend-box.example:18710';
  const status = (code: number) => (async () => ({ status: code, ok: code < 400 })) as unknown as typeof fetch;
  it('is fine when the door answers', async () => {
    const get = vi.fn(status(200));
    expect(await checkDoor(door, get)).toBeNull();
    expect(get.mock.calls[0][0]).toBe(`${door}/agent/health`);
  });
  it('says why in plain words', async () => {
    expect(await checkDoor(door, status(403))).toContain('not sharing with you');
    expect(await checkDoor(door, status(401))).toContain('Tailscale');
    expect(await checkDoor(door, status(404))).toContain('not a Pronis');
    expect(await checkDoor(door, (async () => { throw new Error('x'); }) as typeof fetch)).toContain('Could not reach');
  });
});

describe('doorModel', () => {
  it('asks the desktop shell, and passes its plain-English reason on', async () => {
    expect(await doorModel('https://d', async () => 'm')).toBe('m');
    await expect(doorModel('https://d', async () => { throw 'Sharing is off.'; })).rejects.toThrow('Sharing is off.');
  });
});

describe('site or tailnet door', () => {
  it('is a site only for https without a port and outside ts.net', () => {
    expect(isSiteDoor('https://friend.example')).toBe(true);
    for (const tail of ['https://friend.example:18710', 'https://box.tail1.ts.net', 'http://friend.example', 'nonsense']) {
      expect(isSiteDoor(tail)).toBe(false);
    }
  });
  it('agrees with the shared table the Rust side reads too', () => {
    expect(cases.site.length).toBeGreaterThan(0);
    expect(cases.tailnet.length).toBeGreaterThan(0);
    for (const url of cases.site) expect(isSiteDoor(url), url).toBe(true);
    for (const url of cases.tailnet) expect(isSiteDoor(url), url).toBe(false);
  });
  it('counts tailnet, private and local addresses as tailnet, never a site', () => {
    for (const host of ['100.64.0.1', '100.127.255.254', '10.0.0.5', '172.16.0.1', '172.31.9.9', '192.168.1.20', '127.0.0.1', '169.254.1.1', 'localhost', 'LOCALHOST', 'box.TS.NET', '[fd7a:115c:a1e0::1]']) {
      expect(isSiteDoor(`https://${host}`), host).toBe(false);
    }
    for (const host of ['100.63.0.1', '100.128.0.1', '172.32.0.1', '11.0.0.1', '8.8.8.8']) {
      expect(isSiteDoor(`https://${host}`), host).toBe(true);
    }
  });
  it('reads the two openings the desktop writes as a call for a sign-in', () => {
    expect(needsSignIn(SIGN_IN_NEEDED)).toBe(true);
    expect(needsSignIn(SIGNED_OUT)).toBe(true);
    expect(needsSignIn('This computer is not on your friend’s list yet.')).toBe(false);
  });
});

describe('PKCE', () => {
  it('derives the S256 challenge of a verifier', async () => {
    // Checked against `openssl dgst -sha256 -binary | base64url`; the RFC 7636 appendix B pair is
    // dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk -> E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM.
    expect(await challengeFor('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
  });
  it('makes 43-character base64url tokens that differ every time', () => {
    const a = randomToken();
    expect(a).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(randomToken()).not.toBe(a);
  });
  it('builds the link the browser opens', () => {
    const url = new URL(linkUrl('https://friend.example', 'CH', 'ST'));
    expect(url.origin + url.pathname).toBe('https://friend.example/app/link');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      challenge: 'CH', method: 'S256', redirect: 'pronis://link', state: 'ST', device: 'Pronis on Android',
    });
  });
});

describe('the return from the browser', () => {
  it('reads a code, a refusal, and ignores anything else', () => {
    expect(parseLinkReturn('pronis://link?code=pdc_1&state=S')).toEqual({ code: 'pdc_1', state: 'S' });
    expect(parseLinkReturn('pronis://link?error=access_denied&state=S')).toEqual({ denied: true, state: 'S' });
    for (const other of ['pronis://other?code=x&state=S', 'https://link?code=x', 'pronis://link', 'not a url']) {
      expect(parseLinkReturn(other)).toBeNull();
    }
  });

  const reply = (status: number, body: unknown) => vi.fn(async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;
  const start = async () => {
    let opened = '';
    await beginLink('https://friend.example', async (u) => { opened = u; });
    const q = new URL(opened).searchParams;
    return { state: q.get('state') ?? '', challenge: q.get('challenge') ?? '' };
  };

  it('swaps the code for a token when the state is ours, keeps it, and clears the verifier', async () => {
    const { state, challenge } = await start();
    const verifier = JSON.parse(store.get('pronis-link-pending') ?? '{}').verifier;
    expect(await challengeFor(verifier)).toBe(challenge);
    const post = reply(200, { token: 'pdt_x', login: 'a@b.c', device: 'Pronis on Android' });
    expect(await finishLink(`pronis://link?code=pdc_1&state=${state}`, post)).toEqual({ site: 'https://friend.example', login: 'a@b.c' });
    expect(doorToken()).toBe('pdt_x');
    expect(savedDoor()).toBe('https://friend.example');
    expect(store.has('pronis-link-pending')).toBe(false);
    const [url, init] = (post as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe('https://friend.example/app/token');
    expect(JSON.parse((init as RequestInit).body as string)).toEqual({ code: 'pdc_1', verifier });
  });

  it('ignores a return with another state or with no sign-in waiting, and changes nothing', async () => {
    const post = reply(200, { token: 'pdt_x' });
    expect(await finishLink('pronis://link?code=c&state=S', post)).toBeNull();
    await start();
    expect(await finishLink('pronis://link?code=c&state=forged', post)).toBeNull();
    expect(post).not.toHaveBeenCalled();
    expect(doorToken()).toBe('');
    expect(store.has('pronis-link-pending')).toBe(true);
  });

  it('refuses a token without the device prefix with a plain message instead of keeping it', async () => {
    const { state } = await start();
    await expect(finishLink(`pronis://link?code=c&state=${state}`, reply(200, { token: 'sk-not-ours' }))).rejects.toThrow('unexpected key');
    expect(doorToken()).toBe('');
    expect(linkPending()).toBe(false);
  });

  it('survives the app being killed (kept in localStorage) and expires after ten minutes', async () => {
    const { state } = await start();
    expect(linkPending()).toBe(true);
    const saved = JSON.parse(store.get('pronis-link-pending') ?? '{}');
    expect(typeof saved.at).toBe('number');
    store.set('pronis-link-pending', JSON.stringify({ ...saved, at: Date.now() - 11 * 60 * 1000 }));
    expect(await finishLink(`pronis://link?code=c&state=${state}`, reply(200, { token: 'pdt_x' }))).toBeNull();
    expect(store.has('pronis-link-pending')).toBe(false);
    expect(doorToken()).toBe('');
  });

  it('says so when the person pressed Cancel or the code is refused, and keeps no token', async () => {
    let { state } = await start();
    await expect(finishLink(`pronis://link?error=access_denied&state=${state}`, reply(200, {}))).rejects.toThrow('cancelled');
    ({ state } = await start());
    await expect(finishLink(`pronis://link?code=c&state=${state}`, reply(400, { error: { type: 'bad_code' } }))).rejects.toThrow('refused');
    expect(doorToken()).toBe('');
  });
});

describe('checkDoor on a friend\'s website', () => {
  const site = 'https://friend.example';
  const answer = (status: number, type = 'application/json', kind: ResponseType = 'basic') =>
    (async () => ({ status, ok: status < 400 && status > 0, type: kind, headers: new Headers({ 'content-type': type }) })) as unknown as typeof fetch;
  it('asks for a sign-in when the site answers like a website, not like a door', async () => {
    for (const get of [answer(302), answer(403), answer(401), answer(200, 'text/html'), answer(0, 'text/html', 'opaqueredirect')]) {
      expect(await checkDoor(site, get)).toBe(SIGN_IN_NEEDED);
    }
    expect(await checkDoor(site, answer(200))).toBeNull();
  });
  it('sends the saved token to the saved site only, and reads a refusal of it as signed out', async () => {
    saveDoor(site);
    saveDoorToken('pdt_x');
    const get = vi.fn(answer(401));
    expect(await checkDoor(site, get)).toBe(SIGNED_OUT);
    expect((get.mock.calls[0][1] as RequestInit).headers).toEqual({ Authorization: 'Bearer pdt_x' });
    const other = vi.fn(answer(200));
    await checkDoor('https://other.example', other);
    expect((other.mock.calls[0][1] as RequestInit).headers).toEqual({});
  });
});

describe('signing out', () => {
  it('forgets the device on the site, then the token, and never blocks on a failed call', async () => {
    saveDoorToken('pdt_x');
    const send = vi.fn(async () => new Response(null, { status: 204 })) as unknown as typeof fetch;
    await signOutDoor('https://friend.example', send);
    const [url, init] = (send as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe('https://friend.example/app/token');
    expect(init).toMatchObject({ method: 'DELETE', headers: { Authorization: 'Bearer pdt_x' } });
    expect(doorToken()).toBe('');
    saveDoorToken('pdt_y');
    await signOutDoor('https://friend.example', (async () => { throw new Error('offline'); }) as typeof fetch);
    expect(doorToken()).toBe('');
  });
  it('leaving the door also forgets its address', async () => {
    saveDoor('https://friend.example');
    saveDoorToken('pdt_x');
    await leaveDoor((async () => new Response(null, { status: 204 })) as unknown as typeof fetch);
    expect(savedDoor()).toBe('');
    expect(doorToken()).toBe('');
  });
  it('a 401 signed_out clears the token and tells the app; any other 401 does not', async () => {
    const heard = vi.fn();
    vi.stubGlobal('window', { dispatchEvent: heard });
    saveDoor('https://friend.example');
    saveDoorToken('pdt_x');
    const other = new Response(JSON.stringify({ error: { type: 'unauthenticated' } }), { status: 401 });
    expect(await handleSignedOut(other, 'https://friend.example/agent/x')).toBe(false);
    expect(doorToken()).toBe('pdt_x');
    const out = new Response(JSON.stringify({ error: { type: 'signed_out' } }), { status: 401 });
    expect(await handleSignedOut(out, 'https://friend.example/agent/x')).toBe(true);
    expect(doorToken()).toBe('');
    expect(heard).toHaveBeenCalledTimes(1);
    vi.stubGlobal('window', undefined);
  });
  it('a signed_out from another origin never clears the door token, and the token goes to the door origin only', async () => {
    saveDoor('https://friend.example');
    saveDoorToken('pdt_x');
    const out = () => new Response(JSON.stringify({ error: { type: 'signed_out' } }), { status: 401 });
    expect(await handleSignedOut(out(), 'https://settings-api.example/v1/models')).toBe(false);
    expect(doorToken()).toBe('pdt_x');
    expect(doorTokenFor('https://friend.example/agent/v1/models')).toBe('pdt_x');
    expect(doorTokenFor('https://settings-api.example/v1/models')).toBe('');
    expect(doorTokenFor('/v1/models')).toBe('');
  });
});

describe('the desktop token for the webview', () => {
  const A = 'https://a.example';
  const pair = (site = A, token = 'pdt_d') => vi.fn(async () => [site, token] as [string, string]);
  it('is read once from Rust and kept in memory, never in localStorage', async () => {
    clearDoorToken();
    const invoke = pair();
    expect(await desktopDoorToken(invoke)).toEqual({ site: A, token: 'pdt_d' });
    await desktopDoorToken(invoke);
    expect(invoke).toHaveBeenCalledTimes(1);
    expect(store.size).toBe(0);
    expect(await doorAuth(`${A}/queue`)).toEqual({ Authorization: 'Bearer pdt_d' });
  });
  it('is sent to the site it was made for only, never to another door', async () => {
    await desktopDoorToken(pair());
    for (const other of ['https://x.example/queue', 'https://a.example.evil.example/queue', 'http://a.example/queue', 'nonsense']) {
      expect(await doorAuth(other), other).toEqual({});
    }
  });
  it('is read again after the source changes', async () => {
    const invoke = vi.fn().mockResolvedValueOnce([A, 'pdt_a']).mockResolvedValueOnce(null);
    expect((await desktopDoorToken(invoke)).token).toBe('pdt_a');
    forgetDesktopDoorToken();
    expect((await desktopDoorToken(invoke)).token).toBe('');
    expect(invoke).toHaveBeenCalledTimes(2);
  });
  it('the phone token follows the same rule', async () => {
    saveDoor(A);
    saveDoorToken('pdt_p');
    expect(await doorAuth(`${A}/agent/x`)).toEqual({ Authorization: 'Bearer pdt_p' });
    expect(await doorAuth('https://x.example/queue')).toEqual({});
  });
});

// The desktop reads the door in Rust and hands its error text over; the app must know it as a sign-in step.
describe('the desktop door errors are recognized', () => {
  it('knows the Rust sign-in and signed-out messages, word for word', async () => {
    const rust: string = (await import('../../src-tauri/src/lib.rs?raw')).default;
    for (const name of ['SIGN_IN_NEEDED', 'SIGNED_OUT']) {
      const text = new RegExp(`const ${name}: &str = "([^"]+)";`).exec(rust)?.[1];
      expect(text, name).toBeTruthy();
      expect(needsSignIn(text!), name).toBe(true);
    }
  });

  it('does not take a failed sign-in for the next step', async () => {
    // The door form shows these in red: each is something that went wrong after Sign in was pressed.
    const failures = [
      'Could not reach that address.',
      'Could not open your browser. Open it yourself and try again.',
      'Sign-in cancelled. Press Sign in with Google to try again.',
      'Your friend’s Pronis refused that sign-in. Press Sign in with Google to try again.',
      'Your friend’s Pronis answered with an unexpected key; it may be too old for this. Use Tailscale instead.',
      "Your friend's Pronis did not accept the sign-in (it may have expired). Try again.",
    ];
    for (const message of failures) expect(needsSignIn(message), message).toBe(false);
  });
});
