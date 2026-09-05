import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import type { SourceStatus } from '../lib/sources';

const useSource = vi.fn<(id: string) => SourceStatus>();
vi.mock('../lib/sources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/sources')>()),
  useSource: (id: string) => useSource(id),
}));

import { SurfaceFrame } from './SurfaceFrame';

function render(status: Partial<SourceStatus>): string {
  useSource.mockReturnValue({ id: 'approvals', label: 'Approvals', state: 'ok', since: 0, ...status });
  return renderToStaticMarkup(
    <MemoryRouter>
      <SurfaceFrame source="approvals" title="Approvals" empty="A tool call needing sign-off puts a row here.">
        <ul data-testid="rows">
          <li>row</li>
        </ul>
      </SurfaceFrame>
    </MemoryRouter>,
  );
}

describe('SurfaceFrame', () => {
  it('ok: title and children', () => {
    const html = render({ state: 'ok' });
    expect(html).toContain('Approvals');
    expect(html).toContain('data-testid="rows"');
    expect(html).toContain('data-state="ok"');
  });

  it('empty: title, the sentence, no children', () => {
    const html = render({ state: 'empty' });
    expect(html).toContain('Approvals');
    expect(html).toContain('Nothing yet. A tool call needing sign-off puts a row here.');
    expect(html).not.toContain('data-testid="rows"');
  });

  it('offline: title, the detail verbatim, downtime, the fix link, no children', () => {
    const html = render({ state: 'offline', detail: 'Failed: 502', fix: '/settings', since: Date.now() - 65000 });
    expect(html).toContain('Approvals');
    expect(html).toContain('Failed: 502');
    expect(html).toContain('data-source-chip="approvals"');
    expect(html).toContain('1m');
    expect(html).toContain('href="/settings"');
    expect(html).not.toContain('data-testid="rows"');
  });

  it('absent: title, "not configured" and what it needs — never the offline wording', () => {
    const html = render({ state: 'absent', detail: 'VITE_AGUI_URL set at build time' });
    expect(html).toContain('Approvals');
    expect(html).toContain('not configured');
    expect(html).toContain('needs VITE_AGUI_URL set at build time');
    expect(html).not.toContain('unreachable');
    expect(html).not.toContain('data-testid="rows"');
  });
});
