import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import shippedRaw from '../../public/a2ui-catalog.json?raw';

vi.mock('../lib/store', () => ({ useAppStore: vi.fn() }));
vi.mock('../lib/api', () => ({}));
vi.mock('../components/Desktop/UpdateChecker', () => ({ isAutoUpdateDisabled: () => false, setAutoUpdateDisabled: () => {} }));

import { createCatalogStore } from '../lib/a2ui/catalog';
import { SLOTS, createLayoutStore, mergeLayout } from '../lib/surfaces';
import { InterfaceSection, checkPaste, layoutAsFile } from './SettingsPage';

const json = (body: string) => new Response(body, { status: 200, headers: { 'content-type': 'application/json' } });
const ids = (slots: { id: string }[]) => slots.map((s) => s.id);
const firstError = (kind: 'layout' | 'catalog', text: string) => {
  const check = checkPaste(kind, text);
  if (check.ok) throw new Error(`accepted ${text}`);
  // A stack trace would carry "at <fn>" lines; the message is one line.
  expect(check.message).not.toMatch(/\n\s+at /);
  expect(check.message).not.toContain('\n');
  return check;
};

describe('checkPaste', () => {
  it('accepts a valid ui.json and a valid catalog', () => {
    const layout = checkPaste('layout', JSON.stringify({ slots: [{ id: 'dock-system', order: -1 }, { id: 'dock-now', hidden: true }] }));
    expect(layout.ok && layout.kind === 'layout' && ids(layout.slots.filter((s) => s.zone === 'dock'))).toEqual(['dock-approvals', 'dock-system']);
    const catalog = checkPaste('catalog', shippedRaw);
    expect(catalog.ok && catalog.kind === 'catalog' && Object.keys(catalog.catalog)).toContain('stat');
  });

  it('each malformed input names the first error by its path, not a stack trace', () => {
    expect(firstError('layout', '{ "slots": [ { "id": "x", ')).toMatchObject({ path: 'line 1, column 27' });
    expect(firstError('layout', '{\n  "slots": [\n    { "id": "x" ')).toMatchObject({ path: 'line 3, column 17' });
    expect(firstError('layout', 'nope').path).toMatch(/^(document|line 1, column 1)$/);
    expect(firstError('layout', '[]')).toEqual({ ok: false, path: '/', message: 'layout is not an object' });
    expect(firstError('layout', '{}')).toEqual({ ok: false, path: '/slots', message: 'layout has no "slots" list' });
    expect(firstError('layout', '{"slots":["x"]}')).toMatchObject({ path: '/slots/0' });
    expect(firstError('layout', '{"slots":[{"id":"a"},{"title":1}]}')).toMatchObject({ path: '/slots/1/id' });
    expect(firstError('layout', '{"slots":[{"id":"a","tab":"Bad Tab"}]}')).toMatchObject({ path: '/slots/0/tab' });
    expect(firstError('layout', '{"slots":[{"id":"a","order":"1"}]}')).toMatchObject({ path: '/slots/0/order' });
    expect(firstError('layout', '{"slots":[{"id":"a","hidden":"yes"}]}')).toMatchObject({ path: '/slots/0/hidden' });
    expect(firstError('catalog', '[]')).toMatchObject({ path: '/' });
    expect(firstError('catalog', '{"_comment":"docs"}')).toMatchObject({ path: '/', message: 'catalog defines no components' });
    expect(firstError('catalog', '{"bad/name":{"tag":"div","class":"a"}}')).toMatchObject({ path: '/bad~1name' });
    expect(firstError('catalog', '{"x":"div"}')).toMatchObject({ path: '/x' });
    expect(firstError('catalog', '{"x":{"tag":"script","class":"a"}}')).toMatchObject({ path: '/x/tag', message: 'rule "x" tag "script" is not allowed' });
    expect(firstError('catalog', '{"x":{"tag":"div"}}')).toMatchObject({ path: '/x/class' });
    expect(firstError('catalog', '{"x":{"tag":"div","class":"a","text":1}}')).toMatchObject({ path: '/x/text' });
    expect(firstError('catalog', '{"x":{"tag":"div","class":"a","each":[]}}')).toMatchObject({ path: '/x/each' });
    expect(firstError('catalog', '{"x":{"tag":"div","class":"a","attrs":["on click"]}}')).toMatchObject({ path: '/x/attrs' });
  });
});

describe('layoutAsFile', () => {
  it('writes the layout in effect back as a ui.json that reproduces it', () => {
    const moved = mergeLayout(SLOTS, [{ id: 'cockpit-replay', order: -1, title: 'Sessions' }, { id: 'dock-system', hidden: true }]);
    const text = layoutAsFile(moved);
    const back = checkPaste('layout', text);
    expect(back.ok && back.kind === 'layout' && back.slots).toEqual(moved);
    expect(JSON.parse(text).slots).toContainEqual({ id: 'dock-system', hidden: true });
    expect(checkPaste('layout', layoutAsFile(SLOTS))).toMatchObject({ ok: true, slots: SLOTS });
  });
});

describe('InterfaceSection', () => {
  it('shows both files as held, the switch, and the pasted/reset states through the stores', async () => {
    const layout = createLayoutStore(async () => ({ slots: mergeLayout(SLOTS, [{ id: 'dock-system', order: -1 }]), status: null }), () => true);
    const catalog = createCatalogStore(async () => json(shippedRaw));
    await layout.load();
    await catalog.load();
    const render = () => renderToStaticMarkup(<InterfaceSection layout={layout} catalog={catalog} />);
    let out = render();
    expect(out).toContain('data-ui-custom-switch');
    expect(out).toContain('data-on="true"');
    expect(out).toContain('the layout in effect, written as the file');
    expect(out).toContain('the served file');
    expect(out).toContain('&quot;class&quot;: &quot;a2ui-stat&quot;');
    expect(out).toContain('Nothing pasted.');
    // The current ui.json shows the moved dock-system first.
    const currentLayout = /<pre[^>]*data-ui-current="layout"[^>]*>([\s\S]*?)<\/pre>/.exec(out)![1].replace(/&quot;/g, '"');
    expect(JSON.parse(currentLayout).slots.find((s: { id: string }) => s.id === 'dock-system')).toMatchObject({ order: -1 });

    layout.override({ slots: SLOTS, status: null });
    catalog.override({ panel: { tag: 'div', class: 'pasted-panel' } });
    out = render();
    expect(out).toContain('a pasted catalog, in memory until the next load');
    expect(out).toContain('pasted-panel');
    expect(JSON.parse(/<pre[^>]*data-ui-current="layout"[^>]*>([\s\S]*?)<\/pre>/.exec(out)![1].replace(/&quot;/g, '"')).slots.find((s: { id: string }) => s.id === 'dock-system')).toMatchObject({ order: 2 });

    layout.override(null);
    catalog.override(null);
    expect(layout.get().slots.find((s) => s.id === 'dock-system')?.order).toBe(-1);
    expect(catalog.get().source).toBe('file');
    expect(render()).toContain('a2ui-stat');
  });

  it('a rejected file says so where the file is shown', async () => {
    const layout = createLayoutStore(async () => ({ slots: SLOTS, status: { id: 'ui-config', label: 'Layout file', state: 'offline', since: 1, detail: 'slots[0] has no id' } }), () => true);
    const catalog = createCatalogStore(async () => json('[]'));
    await layout.load();
    await catalog.load();
    const out = renderToStaticMarkup(<InterfaceSection layout={layout} catalog={catalog} />);
    expect(out).toContain('file rejected: slots[0] has no id');
    expect(out).toContain('file rejected: catalog is not an object — built-in vocabulary shown');
  });
});
