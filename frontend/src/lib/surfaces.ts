import { useSyncExternalStore } from 'react';
import type { SourceStatus } from './sources';

export interface SurfaceSlot {
  id: string;
  title: string;
  zone: 'dock' | 'cockpit';
  tab: string;
  order: number;
  /** false ⇒ never removable, whatever a layout file says */
  optional: boolean;
}

/**
 * The hardcoded slot registry. Layer 1 reads it as a constant; a later
 * layout file (ui.json) merges over it — reorder, retitle, move, hide
 * optional — and nothing else.
 */
export const SLOTS: SurfaceSlot[] = [
  { id: 'cockpit-overview', title: 'Overview', zone: 'cockpit', tab: 'overview', order: 0, optional: false },
  { id: 'cockpit-activity', title: 'Activity', zone: 'cockpit', tab: 'activity', order: 1, optional: true },
  { id: 'cockpit-approvals', title: 'Approvals', zone: 'cockpit', tab: 'approvals', order: 2, optional: true },
  { id: 'cockpit-senses', title: 'Senses', zone: 'cockpit', tab: 'senses', order: 3, optional: true },
  { id: 'cockpit-replay', title: 'Replay', zone: 'cockpit', tab: 'replay', order: 4, optional: true },
  { id: 'dock-now', title: 'Now', zone: 'dock', tab: 'now', order: 0, optional: true },
  { id: 'dock-approvals', title: 'Approvals', zone: 'dock', tab: 'approvals', order: 1, optional: true },
  { id: 'dock-system', title: 'System', zone: 'dock', tab: 'system', order: 2, optional: true },
];

export function slotsIn(zone: SurfaceSlot['zone'], slots: SurfaceSlot[] = SLOTS): SurfaceSlot[] {
  return slots.filter((s) => s.zone === zone).sort((a, b) => a.order - b.order);
}

// ---------------------------------------------------------------------------
// Layer 2: the layout file merged over the registry
// ---------------------------------------------------------------------------

export const LAYOUT_URL = '/ui.json';
/** The persisted kill switch; `off` disables the whole custom layer, like `?ui=off`. */
export const CUSTOM_LAYER_KEY = 'oj-ui-custom';

/** One entry of ui.json: what a slot may change, and nothing else. */
export interface LayoutEntry {
  id: string;
  title?: string;
  tab?: string;
  order?: number;
  hidden?: boolean;
}

/** `path` is the JSON pointer of the offending value, so a settings box can point at it. */
export type LayoutCheck = { ok: true; entries: LayoutEntry[] } | { ok: false; error: string; path: string };

// Tab keys land in URLs (`?tab=`) and data attributes, so they stay plain.
const TAB_KEY = /^[a-z][a-z0-9-]*$/;

/** `{ "slots": [...] }`; keys starting with `_` are documentation. One bad entry rejects the file. */
export function validateLayout(raw: unknown): LayoutCheck {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'layout is not an object', path: '/' };
  const slots = (raw as Record<string, unknown>).slots;
  if (!Array.isArray(slots)) return { ok: false, error: 'layout has no "slots" list', path: '/slots' };
  const entries: LayoutEntry[] = [];
  for (const [i, item] of slots.entries()) {
    const at = `slots[${i}]`;
    const path = `/slots/${i}`;
    if (!item || typeof item !== 'object' || Array.isArray(item)) return { ok: false, error: `${at} is not an object`, path };
    const e = item as Record<string, unknown>;
    if (typeof e.id !== 'string' || !e.id) return { ok: false, error: `${at} has no id`, path: `${path}/id` };
    if (e.title !== undefined && typeof e.title !== 'string') return { ok: false, error: `${at} title is not a string`, path: `${path}/title` };
    if (e.tab !== undefined && (typeof e.tab !== 'string' || !TAB_KEY.test(e.tab))) return { ok: false, error: `${at} tab is not a plain key`, path: `${path}/tab` };
    if (e.order !== undefined && typeof e.order !== 'number') return { ok: false, error: `${at} order is not a number`, path: `${path}/order` };
    if (e.hidden !== undefined && typeof e.hidden !== 'boolean') return { ok: false, error: `${at} hidden is not a boolean`, path: `${path}/hidden` };
    entries.push({ id: e.id, title: e.title as string | undefined, tab: e.tab as string | undefined, order: e.order as number | undefined, hidden: e.hidden as boolean | undefined });
  }
  return { ok: true, entries };
}

/**
 * Reorder, retitle, move between tabs, hide optional. An unknown id is
 * ignored; `hidden` on a non-optional slot is ignored, so the file can
 * never remove the chat thread, the ribbon or the Overview tab.
 */
export function mergeLayout(base: SurfaceSlot[], entries: LayoutEntry[]): SurfaceSlot[] {
  const byId = new Map(entries.map((e) => [e.id, e]));
  const merged: SurfaceSlot[] = [];
  for (const slot of base) {
    const e = byId.get(slot.id);
    if (!e) {
      merged.push(slot);
      continue;
    }
    if (e.hidden && slot.optional) continue;
    merged.push({ ...slot, title: e.title ?? slot.title, tab: e.tab ?? slot.tab, order: e.order ?? slot.order });
  }
  return merged;
}

export interface LayoutResult {
  slots: SurfaceSlot[];
  /** the chip to raise; null when the file is absent, valid, or the layer is off */
  status: SourceStatus | null;
}

/** `?ui=off` or a persisted `oj-ui-custom=off` disables the custom layer entirely. */
export function customLayerEnabled(): boolean {
  if (typeof location !== 'undefined' && new URLSearchParams(location.search).get('ui') === 'off') return false;
  try {
    if (typeof localStorage !== 'undefined' && localStorage.getItem(CUSTOM_LAYER_KEY) === 'off') return false;
  } catch {
    // storage denied: nothing persisted, so the layer stays on
  }
  return true;
}

/**
 * Fetches the layout file and merges it over the registry. A missing file
 * is silent; a malformed one is ignored entirely and named on the chip.
 */
export async function loadLayout(
  fetchImpl: () => Promise<Response> = () => fetch(LAYOUT_URL, { cache: 'no-store' }),
  base: SurfaceSlot[] = SLOTS,
  now: () => number = Date.now,
): Promise<LayoutResult> {
  try {
    const res = await fetchImpl();
    // A SPA host answers a missing file with index.html: not a layout, not an error.
    if (!res.ok || !(res.headers.get('content-type') ?? '').includes('json')) return { slots: base, status: null };
    const text = await res.text();
    // The Android asset host answers a missing file with index.html typed by the name asked for.
    if (text.trimStart().startsWith('<')) return { slots: base, status: null };
    const check = validateLayout(JSON.parse(text));
    if (!check.ok) throw new Error(check.error);
    return { slots: mergeLayout(base, check.entries), status: null };
  } catch (err) {
    return {
      slots: base,
      status: { id: 'ui-config', label: 'Layout file', state: 'offline', since: now(), detail: err instanceof Error ? err.message : String(err), fix: '/settings' },
    };
  }
}

export interface LayoutStore {
  load(): Promise<LayoutResult>;
  get(): LayoutResult;
  subscribe(listener: () => void): () => void;
  /** A pasted layout shown in place of the file, in memory only; null drops it and the file's result is back. */
  override(next: LayoutResult | null): void;
}

/**
 * The registry until the file resolves; the merge after. Subscribing is what
 * triggers the fetch, so it happens after the first paint and a file that
 * never answers leaves the baseline in place.
 */
export function createLayoutStore(load: () => Promise<LayoutResult>, enabled: () => boolean = customLayerEnabled, base: SurfaceSlot[] = SLOTS): LayoutStore {
  let loaded: LayoutResult = { slots: base, status: null };
  let pasted: LayoutResult | null = null;
  let loading: Promise<LayoutResult> | null = null;
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach((l) => l());
  const start = () => {
    if (!loading) {
      loading = enabled()
        ? load().then((next) => {
            loaded = next;
            notify();
            return loaded;
          })
        : Promise.resolve(loaded);
    }
    return loading;
  };
  return {
    load: start,
    get: () => pasted ?? loaded,
    override(next) {
      pasted = next;
      notify();
    },
    subscribe(listener) {
      listeners.add(listener);
      void start();
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

export const layoutStore: LayoutStore = createLayoutStore(() => loadLayout());

export function useLayout(store: LayoutStore = layoutStore): LayoutResult {
  return useSyncExternalStore((l) => store.subscribe(l), () => store.get(), () => store.get());
}

/** The slots of one zone under the current layout, in order. */
export function useSlots(zone: SurfaceSlot['zone'], store: LayoutStore = layoutStore): SurfaceSlot[] {
  return slotsIn(zone, useLayout(store).slots);
}

export interface SurfaceTab {
  tab: string;
  /** the first slot's title names the tab */
  title: string;
  slots: SurfaceSlot[];
}

/** Groups a zone's ordered slots by tab: a slot moved into another tab renders under it. */
export function groupTabs(slots: SurfaceSlot[]): SurfaceTab[] {
  const tabs: SurfaceTab[] = [];
  for (const slot of slots) {
    const tab = tabs.find((t) => t.tab === slot.tab);
    if (tab) tab.slots.push(slot);
    else tabs.push({ tab: slot.tab, title: slot.title, slots: [slot] });
  }
  return tabs;
}
