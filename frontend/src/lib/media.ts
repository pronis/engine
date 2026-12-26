// The `media` block the door adds to the models listing: which model draws pictures
// and which makes videos, whether each is running on the box, and whether this
// caller may use it. An older door has no block: nothing is then available.
export interface MediaEntry {
  model: string;
  running: boolean;
  available: boolean;
}
export interface Media {
  image?: MediaEntry;
  video?: MediaEntry;
}

function entryOf(raw: unknown): MediaEntry | undefined {
  const e = raw as Partial<MediaEntry> | null;
  if (!e || typeof e.model !== 'string' || typeof e.running !== 'boolean' || typeof e.available !== 'boolean') return undefined;
  return { model: e.model, running: e.running, available: e.available };
}

/** The media block of a models listing, or null when the door sent none. */
export function parseMedia(listing: unknown): Media | null {
  const raw = (listing as { media?: unknown } | null)?.media;
  if (!raw || typeof raw !== 'object') return null;
  const { image, video } = raw as Record<string, unknown>;
  const media: Media = {};
  if (entryOf(image)) media.image = entryOf(image);
  if (entryOf(video)) media.video = entryOf(video);
  return media;
}

export const videoAvailable = (media: Media | null | undefined): boolean => media?.video?.available === true;
