import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { keepPictures, picturesLoaded, picturesOf } from '../../lib/pictures';
import { asDataUrl, saveFile, type Saved } from '../../lib/save-file';

// The names the engine's image route serves; anything else is never requested.
const IMAGE_NAME = /^[0-9a-f]{32}\.png$/;

/**
 * The made picture: the device's copy, else the engine's as a blob URL, kept
 * on the device so it still shows when the engine (on a phone, the owner's
 * laptop) is out of reach. The fetch carries the engine's own auth, which an
 * <img src> cannot.
 */
export async function fetchImageUrl(name: string): Promise<string> {
  if (!IMAGE_NAME.test(name)) throw new Error('bad image name');
  await picturesLoaded();
  const [kept] = picturesOf(name);
  if (kept) return kept.url;
  const res = await apiFetch(`/v1/images/${name}`);
  if (!res.ok) throw new Error(`image ${res.status}`);
  const blob = await res.blob();
  keepPictures(name, [{ name, url: await asDataUrl(blob, 'image/png') }]);
  return URL.createObjectURL(blob);
}

type Gallery = { save(dataUrl: string, name: string): boolean };

/** The Android app's bridge to the phone's gallery, absent elsewhere. */
export const phoneGallery = () => (window as unknown as { HaiGallery?: Gallery }).HaiGallery;

/** The prompt the image tool was called with, from its arguments as the card holds them. */
export function imagePrompt(args: unknown): string | undefined {
  let value = args;
  if (typeof args === 'string') {
    try {
      value = JSON.parse(args);
    } catch {
      return undefined;
    }
  }
  const prompt = value && typeof value === 'object' ? (value as { prompt?: unknown }).prompt : undefined;
  return typeof prompt === 'string' ? prompt : undefined;
}

/** A saved picture's or video's file name: the first words of what was asked, then part of its id, so two saves never clash. */
export function pictureFileName(name: string, prompt?: string): string {
  const words = (prompt ?? '')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .slice(0, 48)
    .replace(/^-+|-+$/g, '');
  return words ? `${words}-${name.slice(0, 6)}${name.slice(name.lastIndexOf('.'))}` : name;
}

/** Saves a shown picture: into the phone's gallery through the Android app's bridge, else as any made file is saved. */
export async function savePicture(name: string, prompt?: string): Promise<'gallery' | Saved> {
  const [kept] = picturesOf(name);
  if (!kept) return null;
  const fileName = pictureFileName(name, prompt);
  const gallery = phoneGallery();
  if (gallery) return gallery.save(kept.url, fileName) ? 'gallery' : null;
  return saveFile(await (await fetch(kept.url)).blob(), fileName);
}

export function SaveButton({ what, folder, save }: { what: string; folder: string; save: () => Promise<'gallery' | Saved> }) {
  const [saved, setSaved] = useState<'gallery' | Saved | undefined>(undefined);
  return (
    <button
      type="button"
      data-save-picture
      onClick={() => { void save().then(setSaved, () => setSaved(null)); }}
      className="flex items-center gap-1 text-xs mt-1 px-2 py-1 rounded-md"
      style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-secondary)' }}
    >
      <Download size={12} />
      {saved === undefined || saved === 'cancelled' ? `Save ${what}` : saved === 'gallery' ? `Saved to ${folder}` : saved ? 'Saved' : 'Could not save'}
    </button>
  );
}

export function GeneratedImageView({ url, failed, name, prompt }: { url: string | null; failed: boolean; name?: string; prompt?: string }) {
  if (failed) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The image is no longer available.</div>;
  }
  if (!url) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the image…</div>;
  }
  return (
    <div>
      <img src={url} alt="Generated image" className="rounded-md" style={{ maxWidth: '100%', maxHeight: 512 }} />
      {name && <SaveButton what="picture" folder="Pictures" save={() => savePicture(name, prompt)} />}
    </div>
  );
}

export function GeneratedImage({ name, prompt }: { name: string; prompt?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let made: string | null = null;
    let live = true;
    fetchImageUrl(name).then(
      (u) => (live ? ((made = u), setUrl(u)) : URL.revokeObjectURL(u)),
      () => live && setFailed(true),
    );
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [name]);
  return <GeneratedImageView url={url} failed={failed} name={name} prompt={prompt} />;
}
