import { useEffect, useState } from 'react';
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

export function GeneratedImageView({ url, failed }: { url: string | null; failed: boolean }) {
  if (failed) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The image is no longer available.</div>;
  }
  if (!url) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the image…</div>;
  }
  return <img src={url} alt="Generated image" className="rounded-md" style={{ maxWidth: '100%', maxHeight: 512 }} />;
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
  return <GeneratedImageView url={url} failed={failed} />;
}
