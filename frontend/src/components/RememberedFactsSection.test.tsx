import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RememberedFactsView } from './RememberedFactsSection';
import { fetchRememberedFacts, forgetAllFacts, forgetFact } from '../lib/api';

function stubFetch(handler: (url: string, init: RequestInit) => unknown, status = 200) {
  const fn = vi.fn(async (url: string, init: RequestInit = {}) => ({
    ok: status < 400,
    status,
    json: async () => handler(url, init),
  }));
  vi.stubGlobal('fetch', fn);
  vi.stubGlobal('localStorage', { getItem: () => null });
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

const FACTS = [
  { index: 0, text: 'Likes tea.', source: 'remember', created_at: 1 },
  { index: 1, text: 'Lives in Ghent.', source: 'auto', created_at: 2 },
];

describe('remembered facts api', () => {
  it('lists the facts and the switch', async () => {
    const fn = stubFetch(() => ({ enabled: true, facts: FACTS }));
    expect(await fetchRememberedFacts()).toEqual({ enabled: true, facts: FACTS });
    expect(fn.mock.calls[0]![0]).toContain('/v1/memory/facts');
  });

  it('forgets one fact by its place and its text', async () => {
    const fn = stubFetch(() => ({ status: 'forgotten' }));
    await forgetFact(FACTS[1]!);
    const [url, init] = fn.mock.calls[0]!;
    expect(url).toContain('/v1/memory/facts/forget');
    expect(JSON.parse(init!.body as string)).toEqual({ index: 1, text: 'Lives in Ghent.' });
  });

  it('says so when the list changed under the person', async () => {
    stubFetch(() => ({ detail: 'that fact has changed; reload the list' }), 409);
    await expect(forgetFact(FACTS[0]!)).rejects.toThrow(/changed/);
  });

  it('forgets everything', async () => {
    const fn = stubFetch(() => ({ removed: 2 }));
    expect(await forgetAllFacts()).toBe(2);
    expect(fn.mock.calls[0]![0]).toContain('/v1/memory/facts/clear');
  });
});

describe('remembered facts view', () => {
  const noop = () => {};
  const view = (props: Partial<Parameters<typeof RememberedFactsView>[0]>) =>
    renderToStaticMarkup(
      <RememberedFactsView
        enabled
        facts={FACTS}
        busy={false}
        error={null}
        onToggle={noop}
        onForget={noop}
        onClear={noop}
        {...props}
      />,
    );

  it('shows the switch on, each fact with its own delete, and forget everything', () => {
    const html = view({});
    expect(html).toMatch(/role="switch"[^>]*aria-checked="true"[^>]*aria-label="Remember things about me"/);
    expect(html).toContain('Likes tea.');
    expect(html).toContain('aria-label="Forget: Lives in Ghent."');
    expect(html).toContain('Forget everything');
  });

  it('says when nothing is remembered and hides forget everything', () => {
    const html = view({ facts: [] });
    expect(html).toContain('Nothing remembered yet');
    expect(html).not.toContain('Forget everything');
  });

  it('shows the switch off and still lists what was kept before', () => {
    const html = view({ enabled: false });
    expect(html).toMatch(/aria-checked="false"/);
    expect(html).toContain('Likes tea.');
  });

  it('shows an error', () => {
    expect(view({ error: 'that fact has changed; reload the list' })).toContain('reload the list');
  });
});
