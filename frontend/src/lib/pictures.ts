// Pictures attached to chat messages. They are kept in memory, by message id,
// and never written to localStorage: a few photos would fill its ~5 MB and
// every later save of the conversations would fail. shortcut: after the app
// restarts, an old message shows its picture's name only and is resent
// without it; keep them in IndexedDB if people need old pictures back.

export interface Picture {
  name: string;
  url: string;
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
  if (pictures.length) kept.set(messageId, pictures);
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
