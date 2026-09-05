import { Fragment, createElement, type ReactNode } from 'react';
import { SourceChip } from '../../components/SurfaceFrame';
import type { A2uiNode } from '../../types';
import { catalogStore, useA2uiCatalog, type A2uiCatalog, type CatalogStore } from './catalog';

// A payload is untrusted authoring, never code: a node only ever becomes the
// plain element its catalog rule names, values travel as text children and
// data-* attributes, and nothing in it is resolved to a function.

const MAX_DEPTH = 32;
type Scope = Record<string, unknown> | undefined;

const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

const isBinding = (v: unknown): v is { path: unknown } =>
  !!v && typeof v === 'object' && !Array.isArray(v) && 'path' in v;

/** A bare `{path:"name"}` reads the enclosing `each` item; a chat panel has no page model, so anything else is unresolved. */
function resolve(v: unknown, scope: Scope): unknown {
  if (!isBinding(v)) return v;
  const path = String(v.path);
  if (path.startsWith('/') || !scope) return undefined;
  return hasOwn(scope, path) ? scope[path] : undefined;
}

const asText = (v: unknown): string | undefined =>
  typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean' ? String(v) : undefined;

const placeholder = (kind: string, label: string): ReactNode => (
  <span className="a2ui-unknown" data-a2ui-placeholder={kind} role="note">
    ⚠ {label}
  </span>
);

/** One node → one element, or a visible placeholder. Never throws: a bad node costs itself, not its siblings. */
export function buildNode(value: unknown, catalog: A2uiCatalog, scope: Scope = undefined, depth = 0): ReactNode {
  try {
    return build(value, catalog, scope, depth);
  } catch (err) {
    return (
      <span className="a2ui-error" data-a2ui-placeholder="error" role="note">
        ⚠ render error: {err instanceof Error ? err.message : String(err)}
      </span>
    );
  }
}

function build(value: unknown, catalog: A2uiCatalog, scope: Scope, depth: number): ReactNode {
  if (depth > MAX_DEPTH) return placeholder('depth', 'block nested too deep');
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return placeholder('malformed', `malformed node (${Array.isArray(value) ? 'list' : typeof value})`);
  }
  const node = value as Record<string, unknown>;
  const name = node.component;
  const rule = typeof name === 'string' && hasOwn(catalog, name) ? catalog[name] : undefined;
  if (!rule) {
    return (
      <div className="a2ui-unknown" data-unknown-component={String(name)} role="note">
        ⚠ unknown component “{String(name)}”
      </div>
    );
  }
  const props: Record<string, unknown> =
    node.props && typeof node.props === 'object' && !Array.isArray(node.props) ? (node.props as Record<string, unknown>) : {};
  const attrs: Record<string, string> = { className: rule.class, 'data-a2ui': name as string };
  for (const key of rule.attrs ?? []) {
    const t = asText(resolve(props[key], scope));
    if (t !== undefined) attrs[`data-${key}`] = t;
  }
  const kids: ReactNode[] = [];
  if (rule.text) {
    const raw = props[rule.text];
    const t = asText(resolve(raw, scope));
    if (t !== undefined) kids.push(t);
    else if (raw !== undefined) kids.push(<span className="a2ui-unresolved" data-unresolved={rule.text}>—</span>);
  }
  const children = node.children;
  if (children !== undefined && !Array.isArray(children)) {
    kids.push(placeholder('children', 'children is not a list'));
  } else if (children) {
    const items = rule.each && props[rule.each] !== undefined ? resolve(props[rule.each], scope) : undefined;
    if (rule.each && props[rule.each] !== undefined && !Array.isArray(items)) {
      kids.push(<span className="a2ui-unresolved" data-unresolved={rule.each}>—</span>);
    } else if (Array.isArray(items)) {
      items.forEach((item, i) => {
        const itemScope: Scope = item && typeof item === 'object' && !Array.isArray(item) ? (item as Record<string, unknown>) : undefined;
        children.forEach((child, j) => kids.push(<Fragment key={`${i}-${j}`}>{buildNode(child, catalog, itemScope, depth + 1)}</Fragment>));
      });
    } else {
      children.forEach((child, i) => kids.push(<Fragment key={i}>{buildNode(child, catalog, scope, depth + 1)}</Fragment>));
    }
  }
  return createElement(rule.tag, attrs, ...kids);
}

/** The pure renderer: blocks through a given catalog. */
export function A2uiTree({ blocks, catalog }: { blocks: A2uiNode[]; catalog: A2uiCatalog }) {
  return (
    <>
      {blocks.map((block, i) => (
        <Fragment key={i}>{buildNode(block, catalog)}</Fragment>
      ))}
    </>
  );
}

/** A turn's generated blocks over the shared catalog; a catalog that failed to load shows its chip above them. */
export function UiBlocks({ blocks, store = catalogStore }: { blocks: A2uiNode[]; store?: CatalogStore }) {
  const { catalog, source, detail, since } = useA2uiCatalog(store);
  return (
    <div
      data-a2ui-blocks
      className="mb-3 flex flex-col gap-2 rounded-xl p-3 text-sm"
      style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
    >
      {source === 'fallback' && (
        <SourceChip status={{ id: 'a2ui-catalog', label: 'Component catalog', state: 'offline', since, detail }} />
      )}
      <A2uiTree blocks={blocks} catalog={catalog} />
    </div>
  );
}
