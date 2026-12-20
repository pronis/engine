import { renderToStaticMarkup } from 'react-dom/server';
import { StaticRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GUIDE_TEXT, pickLang } from '../lib/guestGuide';
import { SOURCE_CATALOG } from '../types/connectors';

vi.mock('../lib/api', () => ({ isTauri: () => false, checkHealth: () => Promise.resolve(true) }));

import { setGuestMode } from '../lib/guest';
import { GetStartedPage } from './GetStartedPage';
import { GuestGuidePage } from './GuestGuidePage';

const page = () => renderToStaticMarkup(<StaticRouter location="/get-started"><GetStartedPage /></StaticRouter>);
const guide = (tab: 'guide' | 'technical', lang: 'en' | 'fr') => renderToStaticMarkup(<GuestGuidePage initialTab={tab} initialLang={lang} />);

afterEach(() => setGuestMode(false));

describe('the Getting started page', () => {
  it('is the guide in guest mode and the original page outside it', () => {
    vi.stubGlobal('window', { location: { hostname: 'localhost' } });
    setGuestMode(true);
    const g = page();
    expect(g).toContain('data-testid="guest-guide"');
    expect(g).not.toContain('Download for');
    setGuestMode(false);
    const o = page();
    expect(o).not.toContain('data-testid="guest-guide"');
    expect(o).toContain('Download for');
    vi.unstubAllGlobals();
  });
});

describe('the guest guide', () => {
  it('explains the three first-run choices, that Ollama comes with the app, and the phone, in both languages', () => {
    const en = guide('guide', 'en');
    expect(en).toContain('Choosing where the AI comes from');
    expect(en).toContain('A friend’s Pronis');
    expect(en).toContain('Ollama comes with the app');
    expect(en).not.toContain('ollama.com');
    expect(en).toContain('Android phone');
    const fr = guide('guide', 'fr');
    expect(fr).toContain('Choisir d’où vient l’IA');
    expect(fr).toContain('Ollama est fourni avec l’application');
    expect(fr).not.toContain('ollama.com');
  });

  it('shows the Guide tab with its sections, and the Technical tab with its own', () => {
    const basic = guide('guide', 'en');
    expect(basic).toMatch(/role="tab"[^>]*aria-selected="true"[^>]*>(?:<svg.*?<\/svg>)?Guide/);
    for (const s of GUIDE_TEXT.en.sections.guide) expect(basic).toContain(`id="${s.id}"`);
    expect(basic).toContain('What never to paste');
    expect(basic).toContain('Obsidian notes');
    expect(basic).not.toContain('The door');

    const tech = guide('technical', 'en');
    for (const s of GUIDE_TEXT.en.sections.technical) expect(tech).toContain(`id="${s.id}"`);
    expect(tech).toContain('Cannot reach the AI');
    expect(tech).not.toContain('id="never"');
  });

  it('is complete in French, with the same sections as English', () => {
    for (const tab of ['guide', 'technical'] as const) {
      expect(GUIDE_TEXT.en.sections[tab].length).toBeGreaterThan(3);
      expect(GUIDE_TEXT.fr.sections[tab].map((s) => s.id)).toEqual(GUIDE_TEXT.en.sections[tab].map((s) => s.id));
      for (const [i, s] of GUIDE_TEXT.fr.sections[tab].entries()) {
        const e = GUIDE_TEXT.en.sections[tab][i];
        expect([s.steps?.length, s.bullets?.length, s.prompts?.length]).toEqual([e.steps?.length, e.bullets?.length, e.prompts?.length]);
      }
    }
    expect(guide('guide', 'fr')).toContain('Ce qu’il ne faut jamais coller');
    expect(guide('technical', 'fr')).toContain('Impossible de joindre l’IA');
  });

  it('picks the saved language, else the browser’s', () => {
    expect(pickLang('fr', 'en-US')).toBe('fr');
    expect(pickLang(null, 'fr-BE')).toBe('fr');
    expect(pickLang('xx', 'de')).toBe('en');
  });

  it('carries no address, account or name', () => {
    const all = JSON.stringify(GUIDE_TEXT);
    expect(all).not.toMatch(/ts\.net|https?:\/\/|@[a-z]+\.[a-z]/i);
  });
});

describe('the Obsidian card', () => {
  it('gives paths for Windows, Linux and macOS', () => {
    const card = SOURCE_CATALOG.find((c) => c.connector_id === 'obsidian')!;
    const text = card.steps!.map((s) => s.label).join(' ');
    for (const word of ['Windows', 'Linux', 'macOS']) expect(text).toContain(word);
  });
});
