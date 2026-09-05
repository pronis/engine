import { useSyncExternalStore } from 'react';

/** One catalog rule: how a component name becomes a plain element. */
export interface A2uiRule {
  tag: string;
  class: string;
  /** the prop copied in as text content */
  text?: string;
  /** props mirrored onto data-* attributes */
  attrs?: string[];
  /** the prop whose array value repeats the children once per item */
  each?: string;
}

export type A2uiCatalog = Record<string, A2uiRule>;

export const CATALOG_URL = '/a2ui-catalog.json';

// A closed set: a catalog rule naming any other tag is rejected outright, so
// the data file can never grow a script, iframe, form or handler-bearing node.
const SAFE_TAGS = new Set([
  'div', 'span', 'p', 'section', 'article', 'header', 'footer', 'aside', 'nav',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'dl', 'dt', 'dd',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'strong', 'em', 'small', 'code', 'pre', 'blockquote',
]);
// Component names double as data-a2ui values and attr keys as data-* suffixes.
const NAME = /^[a-z][a-z0-9-]*$/i;

/** Enough to show a heading, a paragraph and a list when the file is missing. */
export const FALLBACK_CATALOG: A2uiCatalog = {
  panel: { tag: 'section', class: 'a2ui-panel' },
  heading: { tag: 'h3', class: 'a2ui-heading', text: 'text' },
  text: { tag: 'p', class: 'a2ui-text', text: 'text' },
  list: { tag: 'ul', class: 'a2ui-list', each: 'each' },
  listItem: { tag: 'li', class: 'a2ui-list-item' },
  badge: { tag: 'span', class: 'a2ui-badge', text: 'text' },
};

/** `path` is the JSON pointer of the offending value, so a settings box can point at it. */
export type CatalogCheck = { ok: true; catalog: A2uiCatalog } | { ok: false; error: string; path: string };

const pointer = (key: string) => '/' + key.replace(/~/g, '~0').replace(/\//g, '~1');

/** Keys starting with `_` are documentation, as in the shared file. One bad rule rejects the file. */
export function validateCatalog(raw: unknown): CatalogCheck {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'catalog is not an object', path: '/' };
  const catalog: A2uiCatalog = {};
  for (const [name, rule] of Object.entries(raw as Record<string, unknown>)) {
    if (name.startsWith('_')) continue;
    const path = pointer(name);
    if (!NAME.test(name)) return { ok: false, error: `bad component name "${name}"`, path };
    if (!rule || typeof rule !== 'object' || Array.isArray(rule)) return { ok: false, error: `rule "${name}" is not an object`, path };
    const r = rule as Record<string, unknown>;
    if (typeof r.tag !== 'string' || !SAFE_TAGS.has(r.tag)) return { ok: false, error: `rule "${name}" tag ${JSON.stringify(r.tag)} is not allowed`, path: `${path}/tag` };
    if (typeof r.class !== 'string') return { ok: false, error: `rule "${name}" has no class`, path: `${path}/class` };
    if (r.text !== undefined && typeof r.text !== 'string') return { ok: false, error: `rule "${name}" text is not a string`, path: `${path}/text` };
    if (r.each !== undefined && typeof r.each !== 'string') return { ok: false, error: `rule "${name}" each is not a string`, path: `${path}/each` };
    if (r.attrs !== undefined && (!Array.isArray(r.attrs) || !r.attrs.every((a) => typeof a === 'string' && NAME.test(a)))) {
      return { ok: false, error: `rule "${name}" attrs must be a list of attribute names`, path: `${path}/attrs` };
    }
    catalog[name] = { tag: r.tag, class: r.class, text: r.text as string | undefined, attrs: r.attrs as string[] | undefined, each: r.each as string | undefined };
  }
  if (Object.keys(catalog).length === 0) return { ok: false, error: 'catalog defines no components', path: '/' };
  return { ok: true, catalog };
}

export interface CatalogState {
  catalog: A2uiCatalog;
  /** `pending` until the first fetch settles; `fallback` is the chip-raising state; `pasted` is a settings override */
  source: 'pending' | 'file' | 'fallback' | 'pasted';
  /** the load error, verbatim */
  detail?: string;
  since: number;
}

export interface CatalogStore {
  load(): Promise<CatalogState>;
  get(): CatalogState;
  subscribe(listener: () => void): () => void;
  /** A pasted catalog shown in place of the file, in memory only; null drops it and the file's result is back. */
  override(next: A2uiCatalog | null): void;
}

/** Fetches the catalog once; every subscriber shares the result. */
export function createCatalogStore(fetchImpl: () => Promise<Response>, now: () => number = Date.now): CatalogStore {
  let state: CatalogState = { catalog: FALLBACK_CATALOG, source: 'pending', since: now() };
  let pasted: CatalogState | null = null;
  let loading: Promise<CatalogState> | null = null;
  const listeners = new Set<() => void>();
  const set = (next: Omit<CatalogState, 'since'>) => {
    state = { ...next, since: now() };
    listeners.forEach((l) => l());
  };
  const load = () => {
    if (!loading) {
      loading = (async () => {
        try {
          const res = await fetchImpl();
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const check = validateCatalog(await res.json());
          if (!check.ok) throw new Error(check.error);
          set({ catalog: check.catalog, source: 'file' });
        } catch (err) {
          set({ catalog: FALLBACK_CATALOG, source: 'fallback', detail: err instanceof Error ? err.message : String(err) });
        }
        return state;
      })();
    }
    return loading;
  };
  return {
    load,
    get: () => pasted ?? state,
    override(next) {
      pasted = next ? { catalog: next, source: 'pasted', since: now() } : null;
      listeners.forEach((l) => l());
    },
    subscribe(listener) {
      listeners.add(listener);
      void load();
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

export const catalogStore: CatalogStore = createCatalogStore(() => fetch(CATALOG_URL, { cache: 'no-store' }));

export function useA2uiCatalog(store: CatalogStore = catalogStore): CatalogState {
  return useSyncExternalStore((l) => store.subscribe(l), () => store.get(), () => store.get());
}
