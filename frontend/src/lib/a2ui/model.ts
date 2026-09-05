import { useSyncExternalStore } from 'react';
import { segments } from './bind';

// The data model is the only thing that ticks. A page is a separate JSON tree
// that never holds a live value, so patching the model copies the containers
// along the patched path and touches no page node — the page reads back
// byte-identical however many values have changed.

export interface PatchOp {
  op: 'replace' | 'add' | 'remove';
  path: string;
  value?: unknown;
}

export type PatchResult = { ok: true } | { ok: false; error: string };

export interface ModelStore {
  get(): unknown;
  /** Replaces the whole model with a fresh snapshot. */
  seed(snapshot: unknown): void;
  /** Applies the RFC 6902 replace/add/remove subset atomically: one bad op rejects the whole patch. */
  patch(ops: unknown): PatchResult;
  subscribe(listener: () => void): () => void;
}

type Container = Record<string, unknown> | unknown[];
const INDEX = /^(0|[1-9][0-9]*)$/;
const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

const has = (c: Container, key: string) =>
  Array.isArray(c) ? INDEX.test(key) && Number(key) < c.length : hasOwn(c, key);

/** Copies every container along `segs`, hands the last one to `edit`, and returns the new root; the old root is untouched. */
function copyAlong(node: unknown, segs: string[], edit: (parent: Container, key: string) => void): unknown {
  if (!node || typeof node !== 'object') throw new Error(`cannot step into ${node === null ? 'null' : typeof node}`);
  const [key, ...rest] = segs as [string, ...string[]];
  const copy: Container = Array.isArray(node) ? node.slice() : { ...(node as Record<string, unknown>) };
  if (!rest.length) {
    edit(copy, key);
  } else {
    if (!has(copy, key)) throw new Error(`no member "${key}"`);
    (copy as Record<string, unknown>)[key] = copyAlong((copy as Record<string, unknown>)[key], rest, edit);
  }
  return copy;
}

function applyOp(root: unknown, op: PatchOp): unknown {
  const segs = segments(op.path);
  if (!segs.length) {
    if (op.op === 'remove') throw new Error('cannot remove the whole document');
    return op.value;
  }
  return copyAlong(root, segs, (parent, key) => {
    if (op.op === 'add' && Array.isArray(parent)) {
      if (key === '-') parent.push(op.value);
      else if (INDEX.test(key) && Number(key) <= parent.length) parent.splice(Number(key), 0, op.value);
      else throw new Error(`no index "${key}"`);
      return;
    }
    if (op.op !== 'add' && !has(parent, key)) throw new Error(`no member "${key}"`);
    if (op.op === 'remove') {
      if (Array.isArray(parent)) parent.splice(Number(key), 1);
      else delete parent[key];
    } else {
      (parent as Record<string, unknown>)[key] = op.value;
    }
  });
}

const isOp = (v: unknown): v is PatchOp =>
  !!v && typeof v === 'object' && !Array.isArray(v) &&
  ((v as PatchOp).op === 'replace' || (v as PatchOp).op === 'add' || (v as PatchOp).op === 'remove') &&
  typeof (v as PatchOp).path === 'string';

export function createModelStore(snapshot: unknown = undefined): ModelStore {
  let root = snapshot;
  const listeners = new Set<() => void>();
  const set = (next: unknown) => {
    root = next;
    listeners.forEach((l) => l());
  };
  return {
    get: () => root,
    seed: (next) => set(next),
    patch(ops) {
      if (!Array.isArray(ops)) return { ok: false, error: 'patch is not a list' };
      let next = root;
      try {
        ops.forEach((op, i) => {
          if (!isOp(op)) throw new Error(`op ${i} is not a replace/add/remove with a path`);
          if (op.op !== 'remove' && !('value' in op)) throw new Error(`op ${i} has no value`);
          next = applyOp(next, op);
        });
      } catch (err) {
        return { ok: false, error: err instanceof Error ? err.message : String(err) };
      }
      set(next);
      return { ok: true };
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

/** The app's one page model; a page loader seeds it, a live feed patches it. */
export const modelStore: ModelStore = createModelStore();

export function useA2uiModel(store: ModelStore = modelStore): unknown {
  return useSyncExternalStore((l) => store.subscribe(l), () => store.get(), () => store.get());
}
