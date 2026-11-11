import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

// The phone's engine is the door's: the owner's source, models, keys, services and layout are
// not the guest's to change there, and the door refuses those writes anyway.
const OWNER_ONLY = ['Inference source', 'API Keys', 'Connected services (MCP)', 'Interface', 'API URL', 'Local models (Ollama)'];
const KEPT = ['Appearance', 'Server status', 'Model Defaults', 'Temperature', 'Data', 'Check for updates'];

async function render(phone: boolean): Promise<string> {
  vi.resetModules();
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
  vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
  if (phone) vi.stubEnv('VITE_REMOTE_AGENT', '1');
  const { SettingsPage } = await import('./SettingsPage');
  return renderToStaticMarkup(<SettingsPage />);
}

describe('Settings on the phone', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

  it('leaves out the owner-only sections and keeps the guest ones', async () => {
    const html = await render(true);
    for (const title of KEPT) expect(html).toContain(`>${title}<`);
    for (const title of OWNER_ONLY) expect(html).not.toContain(`>${title}<`);
  });

  it('still shows every section on the desktop', async () => {
    const html = await render(false);
    for (const title of [...KEPT, ...OWNER_ONLY]) expect(html).toContain(`>${title}<`);
  });

  it('gives each slider the whole line on a narrow screen', async () => {
    const sliders = (await render(true)).match(/<input type="range"[^>]*>/g) ?? [];
    expect(sliders.length).toBe(6);
    for (const s of sliders) expect(s).toContain('w-full sm:w-32');
  });
});
