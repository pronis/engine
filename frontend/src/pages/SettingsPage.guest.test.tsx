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
