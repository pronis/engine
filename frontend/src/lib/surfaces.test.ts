import { describe, expect, it } from 'vitest';
import { SLOTS, createLayoutStore, groupTabs, loadLayout, mergeLayout, validateLayout } from './surfaces';

const json = (body: string, status = 200, type = 'application/json') =>
  async () => new Response(body, { status, headers: { 'content-type': type } });
const ids = (slots: { id: string }[]) => slots.map((s) => s.id);

describe('loadLayout', () => {
  it('absent file: the array is identical to SLOTS and no chip is raised', async () => {
    expect(await loadLayout(json('', 404, 'text/plain'))).toEqual({ slots: SLOTS, status: null });
    // A SPA host answers a missing file with index.html — still absent, still silent.
    expect(await loadLayout(json('<!doctype html><html></html>', 200, 'text/html'))).toEqual({ slots: SLOTS, status: null });
    // The Android app's asset host does the same, labelled by the name it was asked for.
    expect(await loadLayout(json('<!DOCTYPE html><html lang="en"></html>', 200, 'application/json'))).toEqual({ slots: SLOTS, status: null });
  });

  it('valid file: reordered, retitled, moved between tabs, optional hidden', async () => {
    const file = JSON.stringify({
      _comment: 'docs',
      slots: [
        { id: 'cockpit-replay', order: -1, title: 'Sessions' },
        { id: 'cockpit-senses', tab: 'overview' },
        { id: 'dock-system', hidden: true },
        { id: 'not-a-slot', hidden: true, order: 0 },
      ],
    });
    const { slots, status } = await loadLayout(json(file));
    expect(status).toBeNull();
    expect(ids(slots.filter((s) => s.zone === 'cockpit').sort((a, b) => a.order - b.order))).toEqual([
      'cockpit-replay', 'cockpit-overview', 'cockpit-activity', 'cockpit-approvals', 'cockpit-senses',
    ]);
    expect(slots.find((s) => s.id === 'cockpit-replay')).toMatchObject({ title: 'Sessions', order: -1, tab: 'replay' });
    expect(slots.find((s) => s.id === 'cockpit-senses')?.tab).toBe('overview');
    expect(ids(slots.filter((s) => s.zone === 'dock'))).toEqual(['dock-now', 'dock-approvals']);
    expect(SLOTS.map((s) => s.id)).toContain('dock-system');
  });

  it('truncated file: identical to SLOTS plus an offline ui-config status naming the parse error', async () => {
    const truncated = '{ "slots": [ { "id": "cockpit-replay", "order": -1 }';
    let expected = '';
    try {
      JSON.parse(truncated);
    } catch (err) {
      expected = (err as Error).message;
    }
    const { slots, status } = await loadLayout(json(truncated), SLOTS, () => 42);
    expect(slots).toEqual(SLOTS);
    expect(status).toEqual({ id: 'ui-config', label: 'Layout file', state: 'offline', since: 42, detail: expected, fix: '/settings' });
  });

  it('invalid shape: ignored entirely, the error names the entry', async () => {
    const { slots, status } = await loadLayout(json(JSON.stringify({ slots: [{ id: 'dock-now', order: 'first' }] })));
    expect(slots).toEqual(SLOTS);
    expect(status).toMatchObject({ id: 'ui-config', state: 'offline', detail: 'slots[0] order is not a number' });
    expect((await loadLayout(json('[]'))).status?.detail).toBe('layout is not an object');
    expect((await loadLayout(json('{"slots":[{"id":"dock-now","tab":"Bad Tab"}]}'))).status?.detail).toBe('slots[0] tab is not a plain key');
  });

  it('a fetch that throws is a chip, not a crash', async () => {
    const { slots, status } = await loadLayout(async () => {
      throw new Error('Failed to fetch');
    });
    expect(slots).toEqual(SLOTS);
    expect(status).toMatchObject({ id: 'ui-config', state: 'offline', detail: 'Failed to fetch' });
  });

  it('hiding a non-optional slot leaves it in place', async () => {
    const file = JSON.stringify({ slots: [{ id: 'cockpit-overview', hidden: true }, { id: 'cockpit-activity', hidden: true }] });
    const { slots, status } = await loadLayout(json(file));
    expect(status).toBeNull();
    expect(slots.find((s) => s.id === 'cockpit-overview')).toEqual(SLOTS[0]);
    expect(slots.find((s) => s.id === 'cockpit-activity')).toBeUndefined();
  });
});

describe('validateLayout / mergeLayout', () => {
  it('accepts only the four changeable keys', () => {
    const check = validateLayout({ slots: [{ id: 'dock-now', title: 'Live', tab: 'live', order: 9, hidden: false, zone: 'cockpit', optional: false }] });
    expect(check).toEqual({ ok: true, entries: [{ id: 'dock-now', title: 'Live', tab: 'live', order: 9, hidden: false }] });
    expect(validateLayout({ slots: [{}] })).toEqual({ ok: false, error: 'slots[0] has no id', path: '/slots/0/id' });
    expect(validateLayout({ slots: [{ id: 'x', hidden: 'yes' }] })).toEqual({ ok: false, error: 'slots[0] hidden is not a boolean', path: '/slots/0/hidden' });
    expect(validateLayout({})).toEqual({ ok: false, error: 'layout has no "slots" list', path: '/slots' });
  });

  it('merge never changes zone or optional and leaves untouched slots as they were', () => {
    const merged = mergeLayout(SLOTS, [{ id: 'dock-now', tab: 'live' }]);
    expect(merged).toHaveLength(SLOTS.length);
    expect(merged.filter((s) => s.id !== 'dock-now')).toEqual(SLOTS.filter((s) => s.id !== 'dock-now'));
    expect(merged.find((s) => s.id === 'dock-now')).toEqual({ ...SLOTS.find((s) => s.id === 'dock-now'), tab: 'live' });
  });
});

describe('layout store', () => {
  it('serves SLOTS before the file resolves, and forever if it never does', async () => {
    const store = createLayoutStore(() => new Promise(() => {}), () => true);
    let notified = 0;
    store.subscribe(() => notified++);
    await Promise.resolve();
    expect(store.get()).toEqual({ slots: SLOTS, status: null });
    expect(notified).toBe(0);
  });

  it('swaps in the merge once, notifying subscribers', async () => {
    const moved = { slots: mergeLayout(SLOTS, [{ id: 'dock-system', order: -1 }]), status: null };
    let calls = 0;
    const store = createLayoutStore(async () => (calls++, moved), () => true);
    let notified = 0;
    store.subscribe(() => notified++);
    store.subscribe(() => notified++);
    expect(await store.load()).toBe(moved);
    expect(store.get()).toBe(moved);
    expect(calls).toBe(1);
    expect(notified).toBe(2);
  });

  it('kill switch: the file is never fetched and the baseline stays', async () => {
    let calls = 0;
    const store = createLayoutStore(async () => (calls++, { slots: [], status: null }), () => false);
    expect(await store.load()).toEqual({ slots: SLOTS, status: null });
    expect(calls).toBe(0);
  });
});

describe('groupTabs', () => {
  it('one tab per distinct key in order, a moved slot under its new tab', () => {
    const slots = mergeLayout(SLOTS, [{ id: 'cockpit-senses', tab: 'overview' }, { id: 'cockpit-replay', order: -1 }])
      .filter((s) => s.zone === 'cockpit')
      .sort((a, b) => a.order - b.order);
    const tabs = groupTabs(slots);
    expect(tabs.map((t) => t.tab)).toEqual(['replay', 'overview', 'activity', 'approvals']);
    expect(tabs[1]).toMatchObject({ title: 'Overview' });
    expect(ids(tabs[1].slots)).toEqual(['cockpit-overview', 'cockpit-senses']);
  });
});
