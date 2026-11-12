import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

describe('Show advanced pages switch', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('is offered to a guest, off by default, and to nobody else', async () => {
    vi.stubGlobal('localStorage', { getItem: () => null });
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    const { SettingsPage } = await import('./SettingsPage');
    const { setGuestMode, getGuestMode } = await import('../lib/guest');
    expect(getGuestMode()).toBeNull();
    expect(renderToStaticMarkup(<SettingsPage />)).not.toContain('Show advanced pages');
    setGuestMode(false);
    expect(renderToStaticMarkup(<SettingsPage />)).not.toContain('Show advanced pages');
    setGuestMode(true);
    const html = renderToStaticMarkup(<SettingsPage />);
    expect(html).toMatch(/<button[^>]*role="switch"[^>]*aria-checked="false"[^>]*aria-label="Show advanced pages"/);
    setGuestMode(false);
  });
});

describe('Remembered facts in Settings', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

  async function render(guest: boolean, phone = false): Promise<string> {
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    if (phone) vi.stubEnv('VITE_REMOTE_AGENT', '1');
    const { SettingsPage } = await import('./SettingsPage');
    const { setGuestMode } = await import('../lib/guest');
    setGuestMode(guest);
    const html = renderToStaticMarkup(<SettingsPage />);
    setGuestMode(false);
    return html;
  }

  it('replaces the document-store knobs for a guest on the desktop', async () => {
    const html = await render(true);
    expect(html).toContain('Remember things about me');
    expect(html).not.toContain('Use memory context');
  });

  it('is not shown to the owner or on the phone, whose engine is the door', async () => {
    expect(await render(false)).not.toContain('Remember things about me');
    expect(await render(true, true)).not.toContain('Remember things about me');
  });
});
