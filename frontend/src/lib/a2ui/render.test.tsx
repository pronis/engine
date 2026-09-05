import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import shippedRaw from '../../../public/a2ui-catalog.json?raw';
import { FALLBACK_CATALOG, createCatalogStore, validateCatalog, type A2uiCatalog } from './catalog';
import { A2uiTree, UiBlocks } from './render';
import type { A2uiNode } from '../../types';

const shippedCheck = validateCatalog(JSON.parse(shippedRaw));
const shipped: A2uiCatalog = shippedCheck.ok ? shippedCheck.catalog : {};

const render = (blocks: unknown[], catalog: A2uiCatalog = shipped) =>
  renderToStaticMarkup(<A2uiTree blocks={blocks as A2uiNode[]} catalog={catalog} />);

const heading = (text: string): A2uiNode => ({ component: 'heading', props: { text } });

describe('a2ui render', () => {
  it('a valid tree yields the catalog tags and classes, values as text and data-*', () => {
    const html = render([
      {
        component: 'panel',
        children: [
          heading('Weather'),
          { component: 'text', props: { text: 'Sunny, 21°' } },
          { component: 'stat', props: { value: 21, label: 'temp', unit: '°C' } },
        ],
      },
    ]);
    expect(html).toContain('<section class="a2ui-panel" data-a2ui="panel">');
    expect(html).toContain('<h3 class="a2ui-heading" data-a2ui="heading">Weather</h3>');
    expect(html).toContain('<p class="a2ui-text" data-a2ui="text">Sunny, 21°</p>');
    expect(html).toContain('data-label="temp"');
    expect(html).toContain('data-unit="°C"');
    expect(html).toContain('>21</div>');
    expect(html).not.toContain('a2ui-unknown');
  });

  it('a payload carrying <script> and an onclick prop yields neither in the markup', () => {
    const html = render([
      {
        component: 'text',
        props: { text: '<script>alert(1)</script>', onclick: 'alert(2)', class: 'evil', style: 'color:red' },
      },
      { component: 'constructor', props: { text: 'prototype walk' } },
      { component: 'toString' },
    ]);
    expect(html).not.toContain('<script');
    expect(html).not.toContain('onclick');
    expect(html).not.toContain('evil');
    expect(html).not.toContain('color:red');
    expect(html).toContain('&lt;script&gt;');
    expect(html).toContain('data-unknown-component="constructor"');
    expect(html).toContain('data-unknown-component="toString"');
  });

  it('an unknown component, a non-object node and a non-list children each become a placeholder; every sibling renders', () => {
    const html = render([
      heading('first'),
      { component: 'widget', props: { text: 'x' } },
      42,
      null,
      ['not', 'a', 'node'],
      { component: 'text', props: { text: 'third' }, children: 'oops' },
      heading('last'),
    ]);
    expect(html).toContain('>first</h3>');
    expect(html).toContain('>third');
    expect(html).toContain('>last</h3>');
    expect(html).toContain('data-unknown-component="widget"');
    expect(html.match(/data-a2ui-placeholder="malformed"/g)).toHaveLength(3);
    expect(html).toContain('data-a2ui-placeholder="children"');
  });

  it('a throwing node becomes a placeholder and leaves its siblings alone', () => {
    const boom = { component: 'text', props: {} as Record<string, unknown> };
    Object.defineProperty(boom.props, 'text', {
      enumerable: true,
      get() {
        throw new Error('boom');
      },
    });
    const html = render([heading('before'), boom, heading('after')]);
    expect(html).toContain('>before</h3>');
    expect(html).toContain('>after</h3>');
    expect(html).toContain('data-a2ui-placeholder="error"');
    expect(html).toContain('boom');
  });

  it('each repeats the children per item and bare {path} bindings read the item; an unresolved binding shows a dash', () => {
    const html = render([
      {
        component: 'list',
        props: { each: [{ name: 'one' }, { name: 'two' }] },
        children: [{ component: 'listItem', children: [{ component: 'badge', props: { text: { path: 'name' } } }] }],
      },
      { component: 'text', props: { text: { path: '/no/model/here' } } },
      { component: 'list', props: { each: 'not-an-array' }, children: [heading('never')] },
    ]);
    expect(html.match(/<li class="a2ui-list-item"/g)).toHaveLength(2);
    expect(html).toContain('>one</span>');
    expect(html).toContain('>two</span>');
    expect(html).toContain('data-unresolved="text"');
    expect(html).toContain('data-unresolved="each"');
    expect(html).not.toContain('never');
  });

  it('each over a model path yields one child per item with per-item values; the model stays readable inside', () => {
    const model = { cpu: { percent: 42 }, procs: [{ name: 'alex', cpu: 3 }, { name: 'sam', cpu: 5 }, { name: 'guild', cpu: 7 }] };
    const html = renderToStaticMarkup(
      <A2uiTree
        catalog={shipped}
        model={model}
        blocks={[
          {
            component: 'statRow',
            props: { each: { path: '/procs' } },
            children: [
              { component: 'stat', props: { value: { path: 'cpu' }, label: { path: 'name' }, unit: { path: '/cpu/percent' } } },
              { component: 'badge', props: { text: { path: 'missing' } } },
            ],
          },
          { component: 'statRow', props: { each: { path: '/nope' } }, children: [heading('never')] },
        ]}
      />,
    );
    expect(html.match(/<div class="a2ui-stat"/g)).toHaveLength(3);
    expect(html).toContain('data-label="alex" data-unit="42">3</div>');
    expect(html).toContain('data-label="sam" data-unit="42">5</div>');
    expect(html).toContain('data-label="guild" data-unit="42">7</div>');
    expect(html.match(/data-unresolved="text"/g)).toHaveLength(3);
    expect(html).toContain('data-unresolved="each"');
    expect(html).not.toContain('never');
  });

  it('covers every component name in the shipped a2ui-catalog.json (drift guard)', () => {
    expect(shippedCheck.ok, shippedCheck.ok ? '' : shippedCheck.error).toBe(true);
    const names = Object.keys(shipped);
    expect(names.length).toBeGreaterThan(0);
    for (const name of names) {
      const rule = shipped[name];
      const props: Record<string, unknown> = {};
      if (rule.text) props[rule.text] = `${name}-text`;
      for (const a of rule.attrs ?? []) props[a] = `${name}-${a}`;
      const html = render([{ component: name, props }]);
      expect(html, name).toContain(`<${rule.tag} class="${rule.class}" data-a2ui="${name}"`);
      if (rule.text) expect(html, name).toContain(`${name}-text`);
      for (const a of rule.attrs ?? []) expect(html, name).toContain(`data-${a}="${name}-${a}"`);
      expect(html, name).not.toContain('a2ui-unknown');
      expect(html, name).not.toContain('a2ui-error');
    }
    // The built-in vocabulary is a subset of the shipped one, so a fallback never invents a component.
    for (const name of Object.keys(FALLBACK_CATALOG)) expect(shipped, name).toHaveProperty(name);
  });
});

describe('a2ui catalog', () => {
  it('rejects a rule naming an unsafe tag or a bad attr key', () => {
    expect(validateCatalog({ x: { tag: 'script', class: 'a' } })).toEqual({ ok: false, error: 'rule "x" tag "script" is not allowed', path: '/x/tag' });
    expect(validateCatalog({ x: { tag: 'div', class: 'a', attrs: ['on click'] } }).ok).toBe(false);
    expect(validateCatalog({ 'bad name': { tag: 'div', class: 'a' } }).ok).toBe(false);
    expect(validateCatalog([]).ok).toBe(false);
    expect(validateCatalog({ _comment: 'only docs' }).ok).toBe(false);
  });

  it('a missing file falls back to the built-in vocabulary and UiBlocks raises the chip', async () => {
    const store = createCatalogStore(async () => new Response('', { status: 404 }), () => 1000);
    const state = await store.load();
    expect(state.source).toBe('fallback');
    expect(state.detail).toBe('HTTP 404');
    expect(state.catalog).toBe(FALLBACK_CATALOG);
    const html = renderToStaticMarkup(<UiBlocks blocks={[heading('still here')]} store={store} />);
    expect(html).toContain('data-a2ui-blocks');
    expect(html).toContain('data-source-chip="a2ui-catalog"');
    expect(html).toContain('data-state="offline"');
    expect(html).toContain('HTTP 404');
    expect(html).toContain('>still here</h3>');
  });

  it('a loaded file is used and no chip shows', async () => {
    const store = createCatalogStore(async () => new Response(shippedRaw, { status: 200, headers: { 'content-type': 'application/json' } }));
    expect((await store.load()).source).toBe('file');
    const html = renderToStaticMarkup(<UiBlocks blocks={[{ component: 'stat', props: { value: 3, label: 'runs' } }]} store={store} />);
    expect(html).not.toContain('data-source-chip');
    expect(html).toContain('data-label="runs"');
  });
});
