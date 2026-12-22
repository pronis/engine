import { afterEach, describe, expect, it, vi } from 'vitest';
import { googleSignInLabel, googleTestUserNote, webBuild } from './guest';
import { BY_CODE, ChatError, chatErrorFromBody, describeChatError, waitingOwnerNote } from './chat-error';
import { GUIDE_TEXT, guideText, type Lang } from './guestGuide';

const LANGS: Lang[] = ['en', 'fr'];
const door = (status: number, code: string) => chatErrorFromBody(status, { error: { message: 'x', type: code, code } });
const words = (v: unknown) => JSON.stringify(v);

describe('website wording never names Tailscale', () => {
  it('guide: every section, step, bullet and paragraph, both languages', () => {
    for (const lang of LANGS) {
      const g = guideText(lang, true);
      expect(g.sections.guide.length).toBeGreaterThan(3);
      expect(g.sections.technical.length).toBeGreaterThan(3);
      expect(words(g).length).toBeGreaterThan(5000);
      expect(words(g).toLowerCase()).not.toContain('tailscale');
    }
  });

  it('guide: the website drops the source choice and keeps the same sections otherwise, in step across languages', () => {
    const ids = (l: Lang) => guideText(l, true).sections.guide.map((s) => s.id);
    expect(ids('en')).toEqual(ids('fr'));
    expect(ids('en')).not.toContain('source');
    expect(GUIDE_TEXT.en.sections.guide.map((s) => s.id)).toContain('source');
    const tech = (l: Lang) => guideText(l, true).sections.technical.find((s) => s.id === 'trouble')!.steps!;
    expect(tech('en')).toHaveLength(tech('fr').length);
    expect(tech('en')).toHaveLength(5);
    expect(tech('en')[0]).toMatch(/reload the page and sign in again with Google/);
  });

  it('chat errors: a door message naming Tailscale never reaches the website', () => {
    for (const lang of LANGS) {
      for (const status of [400, 401, 403, 409]) {
        const err = new ChatError(status, 'some_new_code', 'Sign in to Tailscale and retry.');
        expect(describeChatError(err, lang, true).toLowerCase()).not.toContain('tailscale');
      }
    }
  });

  it('chat errors: a known door code keeps its own text on the website, whatever the status', () => {
    for (const lang of LANGS) {
      expect(describeChatError(new ChatError(401, 'rate_limited', ''), lang, true)).toBe(BY_CODE.rate_limited[lang]);
      expect(describeChatError(new ChatError(403, 'daily_cap', ''), lang, true)).toBe(BY_CODE.daily_cap[lang]);
      expect(describeChatError(new ChatError(400, 'bad', 'Join the tailnet first.'), lang, true).toLowerCase()).not.toContain('tailnet');
      expect(describeChatError(new ChatError(401, 'constructor', ''), lang, true)).toBeTypeOf('string');
    }
  });

  it('chat errors: every code the door sends, plus every status, both languages', () => {
    const codes = Object.keys(BY_CODE);
    expect(codes.length).toBeGreaterThan(15);
    for (const lang of LANGS) {
      for (const code of codes) expect(describeChatError(door(400, code), lang, true).toLowerCase()).not.toContain('tailscale');
      for (const status of [0, 401, 403, 404, 429, 500, 502, 503, 504]) {
        expect(describeChatError(new ChatError(status, '', ''), lang, true).toLowerCase()).not.toContain('tailscale');
      }
    }
  });

  it('chat errors: sign-in expired and refusal say Google', () => {
    expect(describeChatError(door(401, 'unauthenticated'), 'en', true)).toBe('Your sign-in has expired. Reload the page to sign in again with Google, then retry.');
    expect(describeChatError(new ChatError(401, '', ''), 'fr', true)).toMatch(/Rechargez la page.*Google/);
    expect(describeChatError(door(403, 'not_a_guest'), 'en', true)).toMatch(/Google address you signed in with/);
  });

  it('offline note: host computer off or restarting, both languages, with and without a name', () => {
    for (const lang of LANGS) for (const who of ['Sam', '']) {
      expect(waitingOwnerNote(lang, who, true).toLowerCase()).not.toContain('tailscale');
    }
    expect(waitingOwnerNote('en', 'Sam', true)).toBe('Waiting for Sam’s computer. It may be off or restarting. Messages you send stay on this device and go out when it answers.');
  });
});

describe('website Google button says it connects, not signs in', () => {
  it('says Connect Google with what it lets the assistant read, in both languages', () => {
    expect(googleSignInLabel('en', true, false)).toBe('Connect Google');
    expect(googleSignInLabel('fr', true, false)).toBe('Connecter Google');
    expect(googleSignInLabel('en', true, true)).toBe('Waiting for Google…');
    expect(googleSignInLabel('fr', true, true)).toBe('En attente de Google…');
    const en = googleTestUserNote(true, {}, 'en', true)!;
    const fr = googleTestUserNote(true, {}, 'fr', true)!;
    expect(en).toMatch(/Gmail, Calendar and Drive/);
    expect(en).toMatch(/unverified/);
    expect(en).toMatch(/7 days/);
    expect(en).not.toMatch(/Send them your Google address/);
    expect(fr).toMatch(/Gmail.*Agenda.*Drive/);
    expect(fr).toMatch(/pas vérifiée/);
    expect(fr).toMatch(/7 jours/);
    expect(googleTestUserNote(false, {}, 'en', true)).toBeNull();
  });
  it('phone and desktop keep Sign in with Google and the address note', () => {
    expect(googleSignInLabel('en', false, false)).toBe('Sign in with Google');
    expect(googleSignInLabel('fr', false, false)).toBe('Sign in with Google');
    expect(googleSignInLabel('en', false, true)).toBe('Waiting for Google…');
    expect(googleTestUserNote(true, {})).toMatch(/Send them your Google address first/);
    expect(googleTestUserNote(true, {}, 'fr', false)).toMatch(/Send them your Google address first/);
  });
});

describe('phone and desktop wording is unchanged', () => {
  it('guide is the same object, still names Tailscale', () => {
    for (const lang of LANGS) {
      expect(guideText(lang, false)).toBe(GUIDE_TEXT[lang]);
      expect(words(GUIDE_TEXT[lang]).toLowerCase()).toContain('tailscale');
    }
  });
  it('errors and offline note keep the Tailscale texts', () => {
    expect(describeChatError(door(401, 'unauthenticated'), 'en', false)).toBe('You are signed out. Sign in again (Tailscale) and retry.');
    expect(describeChatError(door(403, 'not_a_guest'), 'en', false)).toBe('This account is not on the owner’s guest list.');
    expect(waitingOwnerNote('en', 'Sam', false)).toContain('Check that Tailscale is on');
  });
});

describe('webBuild', () => {
  afterEach(() => vi.unstubAllGlobals().unstubAllEnvs());
  it('is the phone build outside the Tauri webview only', () => {
    vi.stubGlobal('window', {});
    expect(webBuild()).toBe(false);
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    expect(webBuild()).toBe(true);
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    expect(webBuild()).toBe(false);
  });
});

describe('website guide: what runs here and where the data is kept', () => {
  const sect = (l: Lang, web: boolean) => guideText(l, web).sections.guide.find((s) => s.id === 'provenance');

  it('is on the website in both languages, in step, and not in the apps', () => {
    for (const lang of LANGS) {
      const s = sect(lang, true)!;
      expect(s).toBeDefined();
      const text = words(s);
      for (const repo of ['github.com/pronis/engine', 'github.com/pronis/context', 'github.com/pronis/pronis', 'scripts/verify-website.sh']) {
        expect(text).toContain(repo);
      }
      expect(text).not.toMatch(/cocobrain/i);
      expect(sect(lang, false)).toBeUndefined();
    }
    expect(sect('en', true)!.title).toBe('What runs here and where your data is kept');
    expect(sect('en', true)!.paragraphs).toHaveLength(sect('fr', true)!.paragraphs!.length);
    expect(sect('en', true)!.bullets).toHaveLength(sect('fr', true)!.bullets!.length);
  });
});

describe('website guide: the data section does not describe the app', () => {
  const data = (l: Lang, web: boolean) => guideText(l, web).sections.technical.find((s) => s.id === 'data')!;

  it('the website says the host keeps the run log and the app-only claims are gone; the app keeps its text', () => {
    for (const lang of LANGS) {
      const w = words(data(lang, true));
      expect(w).not.toMatch(/never the words|jamais les mots/);
      expect(w).not.toMatch(/Stays on your laptop|Reste sur votre portable/);
      expect(words(data(lang, false))).toMatch(/never the words|jamais les mots/);
    }
    expect(words(data('en', true))).toContain('log of each run');
    expect(data('en', true).bullets).toHaveLength(data('fr', true).bullets!.length);
    expect(data('en', true).title).toBe(data('en', false).title.replace('your laptop', 'your device'));
  });
});
