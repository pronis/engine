import { useSyncExternalStore } from 'react';
import { catalogStore, useA2uiCatalog, type CatalogStore } from '../../lib/a2ui/catalog';
import { modelStore, useA2uiModel, type ModelStore } from '../../lib/a2ui/model';
import { A2uiTree } from '../../lib/a2ui/render';
import { customLayerEnabled } from '../../lib/surfaces';
import type { A2uiNode } from '../../types';
import { ErrorBoundary } from '../ErrorBoundary';
import { SourceChip, SurfaceFrame } from '../SurfaceFrame';

// An authored page is a data file rendered through the closed catalog: it can
// only ever become the elements the catalog names, so the one thing left to
// contain is a page that fails — and that failure must cost its own tab only.

export const PAGES_URL = '/pages/index.json';

export interface AuthoredPage {
  id: string;
  title: string;
  /** the cockpit tab key, `page-<id>`, so it can never shadow a built-in tab */
  tab: string;
  /** the page tree once its file resolves */
  page?: unknown;
  /** why the file could not be used, verbatim */
  error?: string;
}

// The id names a file and lands in a URL, so it stays plain.
const ID = /^[a-z][a-z0-9-]*$/;

type IndexCheck = { ok: true; entries: { id: string; title: string }[] } | { ok: false; error: string };

/** `{ "pages": [{ id, title }] }`; keys starting with `_` are documentation. One bad entry rejects the file. */
export function validatePagesIndex(raw: unknown): IndexCheck {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'pages index is not an object' };
  const pages = (raw as Record<string, unknown>).pages;
  if (!Array.isArray(pages)) return { ok: false, error: 'pages index has no "pages" list' };
  const entries: { id: string; title: string }[] = [];
  for (const [i, item] of pages.entries()) {
    const at = `pages[${i}]`;
    if (!item || typeof item !== 'object' || Array.isArray(item)) return { ok: false, error: `${at} is not an object` };
    const e = item as Record<string, unknown>;
    if (typeof e.id !== 'string' || !ID.test(e.id)) return { ok: false, error: `${at} id is not a plain key` };
    if (typeof e.title !== 'string' || !e.title) return { ok: false, error: `${at} has no title` };
    if (entries.some((p) => p.id === e.id)) return { ok: false, error: `${at} repeats id "${e.id}"` };
    entries.push({ id: e.id, title: e.title });
  }
  return { ok: true, entries };
}

export interface PagesStore {
  load(): Promise<AuthoredPage[]>;
  get(): AuthoredPage[];
  subscribe(listener: () => void): () => void;
}

const isJson = (res: Response) => res.ok && (res.headers.get('content-type') ?? '').includes('json');
const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

/**
 * No tabs until the index resolves; each page's tab appears with the index and
 * its body when its own file lands. Subscribing is what triggers the fetch, so
 * it happens after the first paint, and a file that never answers leaves the
 * baseline alone. A missing index is silent; a malformed one is a single
 * "Pages" tab carrying the error, so it can be read where the pages would be.
 */
export function createPagesStore(
  fetchImpl: (url: string) => Promise<Response> = (url) => fetch(url, { cache: 'no-store' }),
  enabled: () => boolean = customLayerEnabled,
): PagesStore {
  let state: AuthoredPage[] = [];
  let loading: Promise<AuthoredPage[]> | null = null;
  const listeners = new Set<() => void>();
  const set = (next: AuthoredPage[]) => {
    state = next;
    listeners.forEach((l) => l());
  };
  const update = (id: string, patch: Partial<AuthoredPage>) => set(state.map((p) => (p.id === id ? { ...p, ...patch } : p)));
  const loadPage = async (id: string) => {
    try {
      const res = await fetchImpl(`/pages/${id}.json`);
      if (!isJson(res)) throw new Error(`page file "${id}.json" not found`);
      update(id, { page: JSON.parse(await res.text()) });
    } catch (err) {
      update(id, { error: message(err) });
    }
  };
  const start = async () => {
    if (!enabled()) return state;
    try {
      const res = await fetchImpl(PAGES_URL);
      // A SPA host answers a missing file with index.html: no pages, not an error.
      if (!isJson(res)) return state;
      const check = validatePagesIndex(JSON.parse(await res.text()));
      if (!check.ok) throw new Error(check.error);
      set(check.entries.map((e) => ({ ...e, tab: `page-${e.id}` })));
    } catch (err) {
      set([{ id: 'pages', title: 'Pages', tab: 'page-pages', error: message(err) }]);
      return state;
    }
    await Promise.all(state.map((p) => loadPage(p.id)));
    return state;
  };
  return {
    load: () => (loading ??= start()),
    get: () => state,
    subscribe(listener) {
      listeners.add(listener);
      void (loading ??= start());
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

export const pagesStore: PagesStore = createPagesStore();

export function usePages(store: PagesStore = pagesStore): AuthoredPage[] {
  return useSyncExternalStore((l) => store.subscribe(l), () => store.get(), () => store.get());
}

interface AuthoredTabProps {
  page: AuthoredPage;
  catalog?: CatalogStore;
  model?: ModelStore;
}

function PageFrame({ page, catalog: catalogSrc = catalogStore, model: modelSrc = modelStore }: AuthoredTabProps) {
  const { catalog, source, detail, since } = useA2uiCatalog(catalogSrc);
  const model = useA2uiModel(modelSrc);
  // Thrown on purpose: the boundary above is the one error surface, so a file
  // that failed and a render that failed land on the same card, in this tab only.
  if (page.error) throw new Error(page.error);
  if (page.page === undefined) return null;
  const status = { id: `page-${page.id}`, label: page.title, state: 'ok' as const, since: 0 };
  return (
    <SurfaceFrame source={`page-${page.id}`} title={page.title} empty="The page file lists nothing to show." status={status}>
      {source === 'fallback' && (
        <SourceChip status={{ id: 'a2ui-catalog', label: 'Component catalog', state: 'offline', since, detail }} />
      )}
      <A2uiTree blocks={[page.page as A2uiNode]} catalog={catalog} model={model} />
    </SurfaceFrame>
  );
}

/** One authored page as a cockpit tab body: the renderer, in a frame, behind its own boundary. */
export function AuthoredTab(props: AuthoredTabProps) {
  return (
    <div data-authored-page={props.page.id}>
      <ErrorBoundary>
        <PageFrame {...props} />
      </ErrorBoundary>
    </div>
  );
}
