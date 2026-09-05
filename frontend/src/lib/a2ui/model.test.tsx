import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import shippedRaw from '../../../public/a2ui-catalog.json?raw';
import { validateCatalog, type A2uiCatalog } from './catalog';
import { createModelStore } from './model';
import { A2uiTree } from './render';
import type { A2uiNode } from '../../types';

const check = validateCatalog(JSON.parse(shippedRaw));
const catalog: A2uiCatalog = check.ok ? check.catalog : {};

const seed = () => ({ cpu: { percent: 42 }, procs: [{ name: 'alex', cpu: 3 }, { name: 'sam', cpu: 5 }] });

describe('a2ui model', () => {
  it('replace, add and remove land at their paths and the previous root is left untouched', () => {
    const before = seed();
    const store = createModelStore(before);
    expect(store.patch([
      { op: 'replace', path: '/cpu/percent', value: 55 },
      { op: 'add', path: '/cpu/temp', value: 61 },
      { op: 'add', path: '/procs/-', value: { name: 'guild', cpu: 1 } },
      { op: 'add', path: '/procs/0', value: { name: 'first', cpu: 0 } },
      { op: 'remove', path: '/procs/2' },
    ])).toEqual({ ok: true });
    expect(store.get()).toEqual({ cpu: { percent: 55, temp: 61 }, procs: [{ name: 'first', cpu: 0 }, { name: 'alex', cpu: 3 }, { name: 'guild', cpu: 1 }] });
    expect(before).toEqual(seed());
  });

  it('one bad op rejects the whole patch and notifies nobody', () => {
    const store = createModelStore(seed());
    let calls = 0;
    store.subscribe(() => calls++);
    expect(store.patch([{ op: 'replace', path: '/cpu/percent', value: 1 }, { op: 'replace', path: '/cpu/none', value: 2 }])).toEqual({ ok: false, error: 'no member "none"' });
    expect(store.patch([{ op: 'remove', path: '/cpu/percent/x' }]).ok).toBe(false);
    expect(store.patch([{ op: 'move', path: '/a' }]).ok).toBe(false);
    expect(store.patch([{ op: 'add', path: '/x' }]).ok).toBe(false);
    expect(store.patch([{ op: 'remove', path: '' }]).ok).toBe(false);
    expect(store.patch({ op: 'replace', path: '/cpu/percent', value: 1 }).ok).toBe(false);
    expect(store.get()).toEqual(seed());
    expect(calls).toBe(0);
    expect(store.patch([{ op: 'replace', path: '', value: { fresh: true } }])).toEqual({ ok: true });
    expect(store.get()).toEqual({ fresh: true });
    expect(calls).toBe(1);
  });

  it('round-trip: the page JSON is byte-identical after seeding, rendering and patching the model', () => {
    const fed = JSON.stringify({
      component: 'page',
      props: { title: 'System' },
      children: [
        { component: 'section', props: { heading: 'CPU' }, children: [{ component: 'stat', props: { value: { path: '/cpu/percent' }, label: 'cpu', unit: '%' } }] },
        { component: 'statRow', props: { each: { path: '/procs' } }, children: [{ component: 'stat', props: { value: { path: 'cpu' }, label: { path: 'name' } } }] },
      ],
    });
    const page = JSON.parse(fed) as A2uiNode;
    const store = createModelStore(seed());
    const render = () => renderToStaticMarkup(<A2uiTree blocks={[page]} catalog={catalog} model={store.get()} />);
    const first = render();
    expect(first).toContain('data-unit="%">42</div>');
    expect(first).toContain('data-label="alex">3</div>');
    expect(store.patch([{ op: 'replace', path: '/cpu/percent', value: 99 }, { op: 'replace', path: '/procs/0/cpu', value: 8 }])).toEqual({ ok: true });
    const second = render();
    expect(second).toContain('data-unit="%">99</div>');
    expect(second).toContain('data-label="alex">8</div>');
    expect(second).not.toContain('>42<');
    expect(JSON.stringify(page)).toBe(fed);
    expect(JSON.stringify(store.get())).not.toContain('component');
  });
});
