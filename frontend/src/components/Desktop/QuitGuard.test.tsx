import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  // the store reads localStorage at import; this suite runs in node
  (globalThis as Record<string, unknown>).localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
});

import { CloseDialog } from './QuitGuard';

const noop = () => {};

describe('the close dialog', () => {
  it('says the answer will stop and offers Close and Keep open', () => {
    const html = renderToStaticMarkup(<CloseDialog lang="en" onClose={noop} onStay={noop} />);
    expect(html).toContain('stops');
    expect(html).toContain('>Close<');
    expect(html).toContain('>Keep open<');
  });
  it('speaks French', () => {
    const html = renderToStaticMarkup(<CloseDialog lang="fr" onClose={noop} onStay={noop} />);
    expect(html).toContain('>Fermer<');
    expect(html).toContain('>Garder ouverte<');
  });
});
