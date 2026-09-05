import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import shippedRaw from '../../../public/a2ui-catalog.json?raw';
import indexRaw from '../../../public/pages/index.json?raw';
import systemRaw from '../../../public/pages/system.json?raw';
import { createCatalogStore } from '../../lib/a2ui/catalog';
import { createModelStore } from '../../lib/a2ui/model';
import { AuthoredTab, createPagesStore, validatePagesIndex, type AuthoredPage } from './AuthoredTab';

const json = (body: string) => new Response(body, { status: 200, headers: { 'content-type': 'application/json' } });
const html = () => new Response('<!doctype html>', { status: 200, headers: { 'content-type': 'text/html' } });

const catalog = createCatalogStore(async () => json(shippedRaw));
await catalog.load();

const render = (page: AuthoredPage, model: unknown = undefined) =>
  renderToStaticMarkup(
    <MemoryRouter>
      <AuthoredTab page={page} catalog={catalog} model={createModelStore(model)} />
    </MemoryRouter>,
  );

const entry = (id: string, over: Partial<AuthoredPage> = {}): AuthoredPage => ({ id, title: id, tab: `page-${id}`, ...over });

describe('AuthoredTab', () => {
  it('a broken page: every valid sibling renders and each bad node is its own placeholder', () => {
    const page = {
      component: 'page',
      props: { title: 'Broken' },
      children: [
        { component: 'section', props: { heading: 'Good section' }, children: [{ component: 'text', props: { text: 'still here' } }] },
        { component: 'widget', props: { text: 'no such component' } },
        { component: 'stat', props: { value: { path: '/nope/percent' }, label: 'cpu' } },
        'a bare string where a node belongs',
        { component: 'text', props: { text: 'last sibling' } },
      ],
    };
    const out = render(entry('broken', { page }), { cpu: { percent: 1 } });
    expect(out).toContain('data-authored-page="broken"');
    expect(out).toContain('data-surface="page-broken"');
    expect(out).toContain('data-state="ok"');
    expect(out).toContain('<div class="a2ui-page" data-a2ui="page">Broken');
    expect(out).toContain('Good section');
    expect(out).toContain('still here');
    expect(out).toContain('last sibling');
    expect(out).toContain('data-unknown-component="widget"');
    expect(out).toContain('data-unresolved="value"');
    expect(out).toContain('data-a2ui-placeholder="malformed"');
    expect(out).toContain('malformed node (string)');
    expect(out).not.toContain('no such component');
    expect(out).not.toContain('Something went wrong');
  });

  it('the shipped System page renders its stats and list; with no feed every binding is a dash', () => {
    const out = render(entry('system', { title: 'System', page: JSON.parse(systemRaw) }));
    expect(out).toContain('<div class="a2ui-page" data-a2ui="page">System');
    expect(out.match(/class="a2ui-stat"/g)).toHaveLength(3);
    expect(out).toContain('data-label="CPU"');
    expect(out).toContain('data-unresolved="value"');
    expect(out).toContain('data-unresolved="each"');
    expect(out).not.toContain('a2ui-unknown');
    const fed = render(entry('system', { title: 'System', page: JSON.parse(systemRaw) }), { cpu: { percent: 42 }, procs: [{ name: 'alex' }, { name: 'sam' }] });
    expect(fed).toContain('data-unit="%">42<');
    expect(fed).toContain('>alex<');
    expect(fed).toContain('>sam<');
  });

  it('a page that failed to load throws its error verbatim for the boundary; a pending page renders nothing', () => {
    // Static rendering has no boundaries, so the throw itself is what is observable here; check.sh watches the card.
    expect(() => render(entry('broken', { error: 'Unexpected end of JSON input' }))).toThrow('Unexpected end of JSON input');
    expect(render(entry('pending'))).toBe('<div data-authored-page="pending"></div>');
  });
});

describe('pages index', () => {
  it('validates ids and titles and rejects one bad entry', () => {
    expect(validatePagesIndex(JSON.parse(indexRaw))).toEqual({ ok: true, entries: [{ id: 'system', title: 'System' }] });
    expect(validatePagesIndex([])).toEqual({ ok: false, error: 'pages index is not an object' });
    expect(validatePagesIndex({ pages: 'system' })).toEqual({ ok: false, error: 'pages index has no "pages" list' });
    expect(validatePagesIndex({ pages: [{ id: 'Bad Id', title: 'x' }] })).toEqual({ ok: false, error: 'pages[0] id is not a plain key' });
    expect(validatePagesIndex({ pages: [{ id: 'a', title: '' }] })).toEqual({ ok: false, error: 'pages[0] has no title' });
    expect(validatePagesIndex({ pages: [{ id: 'a', title: 'A' }, { id: 'a', title: 'B' }] })).toEqual({ ok: false, error: 'pages[1] repeats id "a"' });
  });

  it('the store: tabs with the index, bodies with their files, a broken file its error, a missing index nothing', async () => {
    const files: Record<string, Response> = {
      '/pages/index.json': json('{"pages":[{"id":"system","title":"System"},{"id":"broken","title":"Broken"},{"id":"gone","title":"Gone"}]}'),
      '/pages/system.json': json(systemRaw),
      '/pages/broken.json': json('{"component":"page","props":{"title":'),
      '/pages/gone.json': html(),
    };
    const store = createPagesStore(async (url) => files[url], () => true);
    let notified = 0;
    store.subscribe(() => notified++);
    const pages = await store.load();
    expect(pages.map((p) => [p.id, p.tab, p.title])).toEqual([['system', 'page-system', 'System'], ['broken', 'page-broken', 'Broken'], ['gone', 'page-gone', 'Gone']]);
    expect(pages[0].page).toEqual(JSON.parse(systemRaw));
    expect(pages[1].error).toMatch(/JSON/);
    expect(pages[2].error).toBe('page file "gone.json" not found');
    expect(notified).toBeGreaterThanOrEqual(4);
    expect(store.get()).toBe(pages);

    expect(await createPagesStore(async () => html(), () => true).load()).toEqual([]);
    const bad = await createPagesStore(async () => json('{"pages":[{"id":"x"}]}'), () => true).load();
    expect(bad).toEqual([{ id: 'pages', title: 'Pages', tab: 'page-pages', error: 'pages[0] has no title' }]);
  });

  it('the kill switch: with the custom layer off nothing is fetched and there are no pages', async () => {
    const fetchImpl = vi.fn(async () => json(indexRaw));
    const store = createPagesStore(fetchImpl, () => false);
    store.subscribe(() => {});
    expect(await store.load()).toEqual([]);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});
