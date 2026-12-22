import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

const SHA = '0123456789abcdef0123456789abcdef01234567';

async function render(opts: { web: boolean; android?: boolean; commit?: string; lang?: string }): Promise<string> {
  vi.resetModules();
  vi.unstubAllEnvs();
  vi.stubGlobal('localStorage', { getItem: (k: string) => (k === 'guest-guide-lang' ? opts.lang ?? null : null), setItem: () => {} });
  vi.stubGlobal('window', opts.android ? { __TAURI_INTERNALS__: {} } : {});
  if (opts.web) vi.stubEnv('VITE_REMOTE_AGENT', '1');
  if (opts.commit) vi.stubEnv('VITE_BUILD_COMMIT', opts.commit);
  const { SettingsPage } = await import('./SettingsPage');
  return renderToStaticMarkup(<SettingsPage />);
}

describe('Settings names the commit the website was built from', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

  it('shows the short sha, linked to the full commit, and a link to the guide section (English)', async () => {
    const html = await render({ web: true, commit: SHA, lang: 'en' });
    expect(html).toContain('This site runs the open-source Pronis engine, commit <a');
    expect(html).toContain(`href="https://github.com/pronis/engine/commit/${SHA}"`);
    expect(html).toContain('>0123456<');
    expect(html).toContain('href="/get-started#provenance"');
    expect(html).toContain('How to check it');
  });

  it('is in French when the guest chose French', async () => {
    const html = await render({ web: true, commit: SHA, lang: 'fr' });
    expect(html).toContain('Ce site fait tourner le moteur Pronis open source, commit');
    expect(html).toContain('Comment le vérifier');
  });

  it('keeps -dirty in the visible name and strips it from the link', async () => {
    const html = await render({ web: true, commit: `${SHA}-dirty` });
    expect(html).toContain('>0123456-dirty<');
    expect(html).toContain(`href="https://github.com/pronis/engine/commit/${SHA}"`);
  });

  it('is absent off the website: desktop, Android app, and a website build without a commit', async () => {
    expect(await render({ web: false, commit: SHA })).not.toContain('open-source Pronis engine');
    expect(await render({ web: true, android: true, commit: SHA })).not.toContain('open-source Pronis engine');
    expect(await render({ web: true })).not.toContain('open-source Pronis engine');
  });
});

describe('Settings on the website has no app updates', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

  it('drops the Updates card on the website, where a reload is the update, and keeps it in the apps', async () => {
    expect(await render({ web: true, commit: SHA })).not.toContain('Check for updates');
    expect(await render({ web: false })).toContain('Check for updates');
    expect(await render({ web: true, android: true })).toContain('Check for updates');
  });
});
