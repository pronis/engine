import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { keepPictures, picturesLoaded, picturesOf } from '../../lib/pictures';

// The names the engine's image route serves; anything else is never requested.
const IMAGE_NAME = /^[0-9a-f]{32}\.png$/;

async function asDataUrl(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return `data:${blob.type || 'image/png'};base64,${btoa(s)}`;
}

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
  keepPictures(name, [{ name, url: await asDataUrl(blob) }]);
  return URL.createObjectURL(blob);
}

type Gallery = { save(dataUrl: string, name: string): boolean };

/** Saves a shown picture: into the phone's gallery through the Android app's bridge, else as a browser download. */
export function savePicture(name: string): 'gallery' | 'download' | null {
  const [kept] = picturesOf(name);
  if (!kept) return null;
  const gallery = (window as unknown as { HaiGallery?: Gallery }).HaiGallery;
  if (gallery) return gallery.save(kept.url, name) ? 'gallery' : null;
  const a = document.createElement('a');
  a.href = kept.url;
  a.download = name;
  a.click();
  return 'download';
}

function SaveButton({ name }: { name: string }) {
  const [saved, setSaved] = useState<'gallery' | 'download' | null | undefined>(undefined);
  return (
    <button
      type="button"
      data-save-picture
      onClick={() => setSaved(savePicture(name))}
      className="flex items-center gap-1 text-xs mt-1 px-2 py-1 rounded-md"
      style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-secondary)' }}
    >
      <Download size={12} />
      {saved === undefined ? 'Save picture' : saved === 'gallery' ? 'Saved to Pictures' : saved ? 'Downloaded' : 'Could not save'}
    </button>
  );
}

export function GeneratedImageView({ url, failed, name }: { url: string | null; failed: boolean; name?: string }) {
  if (failed) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The image is no longer available.</div>;
  }
  if (!url) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the image…</div>;
  }
  return (
    <div>
      <img src={url} alt="Generated image" className="rounded-md" style={{ maxWidth: '100%', maxHeight: 512 }} />
      {name && <SaveButton name={name} />}
    </div>
  );
}

export function GeneratedImage({ name }: { name: string }) {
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
  return <GeneratedImageView url={url} failed={failed} name={name} />;
}
