// Bindings are the only way a page reads data: a `{path}` prop is looked up,
// never evaluated, and a lookup that fails yields UNRESOLVED so the renderer can
// show a placeholder instead of throwing or blanking.

/** What a binding resolves against: the page's data model, and inside an `each` the current item. */
export interface Scope {
  model?: unknown;
  item?: unknown;
}

export const UNRESOLVED: unique symbol = Symbol('a2ui.unresolved');

const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
const INDEX = /^(0|[1-9][0-9]*)$/;

export const isBinding = (v: unknown): v is { path: unknown } =>
  !!v && typeof v === 'object' && !Array.isArray(v) && 'path' in v;

/** RFC 6901 steps: "/a/b" and "a/b" both give ["a","b"], "" gives none; ~1 and ~0 unescape as in the RFC. */
export function segments(path: string): string[] {
  const p = path.startsWith('/') ? path.slice(1) : path;
  return p === '' ? [] : p.split('/').map((s) => s.replace(/~1/g, '/').replace(/~0/g, '~'));
}

/** Walks `path` from `root`; a missing key, an index out of range or a step into a non-object is UNRESOLVED, never a throw. */
export function atPath(root: unknown, path: string): unknown {
  let cur = root;
  for (const seg of segments(path)) {
    if (Array.isArray(cur)) {
      if (!INDEX.test(seg) || Number(seg) >= cur.length) return UNRESOLVED;
      cur = cur[Number(seg)];
    } else if (cur && typeof cur === 'object' && hasOwn(cur, seg)) {
      cur = (cur as Record<string, unknown>)[seg];
    } else {
      return UNRESOLVED;
    }
  }
  return cur;
}

/** A leading slash reads the model, a bare path the enclosing `each` item; anything that is not a binding passes through. */
export function bind(value: unknown, scope: Scope): unknown {
  if (!isBinding(value)) return value;
  if (typeof value.path !== 'string') return UNRESOLVED;
  const root = value.path.startsWith('/') ? scope.model : scope.item;
  return root === undefined ? UNRESOLVED : atPath(root, value.path);
}
