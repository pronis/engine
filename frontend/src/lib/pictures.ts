// Pictures attached to chat messages, by message id: in memory, and in
// IndexedDB so they come back after a restart. Never in localStorage: a few
// photos would fill its ~5 MB and every later save of the conversations
// would fail.

export interface Picture {
  name: string;
  url: string;
}

// Where pictures outlive the app. Writes are best effort: a picture that
// could not be stored still shows and is sent until the app closes.
export interface PictureStore {
  put(messageId: string, pictures: Picture[]): Promise<void>;
  all(): Promise<[string, Picture[]][]>;
  remove(messageIds: string[]): Promise<void>;
}

const DB_NAME = 'openjarvis-pictures';
const STORE = 'pictures';

function request<T>(r: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}

function indexedDbStore(): PictureStore | null {
  if (typeof indexedDB === 'undefined') return null;
  let db: Promise<IDBDatabase> | null = null;
  const open = () => {
    if (!db) {
      const r = indexedDB.open(DB_NAME, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(STORE);
      db = request(r);
    }
    return db;
  };
  const tx = async (mode: IDBTransactionMode) => (await open()).transaction(STORE, mode).objectStore(STORE);
  return {
    async put(id, pictures) {
      await request((await tx('readwrite')).put(pictures, id));
    },
    async all() {
      const s = await tx('readonly');
      const [keys, values] = await Promise.all([request(s.getAllKeys()), request(s.getAll())]);
      return keys.map((k, i) => [String(k), values[i] as Picture[]]);
    },
    async remove(ids) {
      const s = await tx('readwrite');
      await Promise.all(ids.map((id) => request(s.delete(id))));
    },
  };
}

let store: PictureStore | null | undefined;
const storeOf = () => (store === undefined ? (store = indexedDbStore()) : store);

export function setPictureStore(s: PictureStore | null): void {
  store = s;
}

// Components showing pictures re-render when the stored ones arrive.
let version = 0;
const listeners = new Set<() => void>();
export const subscribePictures = (l: () => void) => (listeners.add(l), () => void listeners.delete(l));
export const picturesVersion = () => version;
function changed(): void {
  version++;
  listeners.forEach((l) => l());
}

// The stored pictures of the messages still in a conversation, and the made
// pictures they show (keyed by file name); the others belong to deleted chats
// and are dropped.
let loaded: Promise<void> = Promise.resolve();
export const picturesLoaded = () => loaded;
export function loadPictures(liveIds: Set<string>): Promise<void> {
  return (loaded = load(liveIds));
}

async function load(liveIds: Set<string>): Promise<void> {
  const s = storeOf();
  if (!s) return;
  try {
    const dead: string[] = [];
    for (const [id, pictures] of await s.all()) {
      if (!liveIds.has(id)) dead.push(id);
      else if (!kept.has(id)) kept.set(id, pictures);
    }
    if (dead.length) await s.remove(dead);
  } catch {
    return; // no stored pictures: the chats still show their names
  }
  changed();
}

// The longest side a picture is sent at: enough to read a receipt, small
// enough that a photo is a few hundred kilobytes and ~2000 image tokens.
export const PICTURE_MAX_SIDE = 1280;
const JPEG_QUALITY = 0.85;
// The door refuses a body over 4 MB; pictures get at most this many characters
// of it, the newest first, so a long chat with photos is never refused whole.
export const PICTURE_BUDGET_CHARS = 3_000_000;

const kept = new Map<string, Picture[]>();

export function keepPictures(messageId: string, pictures: Picture[]): void {
  if (!pictures.length) return;
  kept.set(messageId, pictures);
  storeOf()?.put(messageId, pictures).catch(() => {});
}

export function picturesOf(messageId: string): Picture[] {
  return kept.get(messageId) ?? [];
}

// An edited or regenerated message, or one sent once the server is back,
// keeps the pictures it had: handed over here, taken by the next send.
let carried: Picture[] = [];

export function carryPictures(messageIds: string[]): void {
  carried = messageIds.flatMap(picturesOf);
}

export function takeCarried(): Picture[] {
  const out = carried;
  carried = [];
  return out;
}

// The chat as the engine gets it: each message's pictures go beside its text,
// newest first while they fit the budget. An older picture left out still has
// the answer about it in the chat.
export function withPictures<M extends { id: string; role: string; content: string }>(
  messages: M[],
  budget = PICTURE_BUDGET_CHARS,
): { role: string; content: string; images?: string[] }[] {
  let left = budget;
  const out: { role: string; content: string; images?: string[] }[] = [];
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    const images: string[] = [];
    for (const p of picturesOf(m.id)) {
      if (p.url.length > left) continue;
      left -= p.url.length;
      images.push(p.url);
    }
    out.unshift(images.length ? { role: m.role, content: m.content, images } : { role: m.role, content: m.content });
  }
  return out;
}

// A picked photo as a JPEG data URL no larger than PICTURE_MAX_SIDE. The
// browser applies the photo's EXIF rotation when it draws it.
export async function shrinkPicture(file: File): Promise<string> {
  const src = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = src;
    await img.decode();
    const scale = Math.min(1, PICTURE_MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('no canvas');
    // JPEG has no transparency: a see-through PNG would turn black.
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', JPEG_QUALITY);
  } finally {
    URL.revokeObjectURL(src);
  }
}
