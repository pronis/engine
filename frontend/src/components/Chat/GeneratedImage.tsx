import { useEffect, useState } from 'react';
import { apiFetch } from '../../lib/api';

// The names the engine's image route serves; anything else is never requested.
const IMAGE_NAME = /^[0-9a-f]{32}\.png$/;

/** The engine's saved picture as a blob URL. The fetch carries the engine's own auth, which an <img src> cannot. */
export async function fetchImageUrl(name: string): Promise<string> {
  if (!IMAGE_NAME.test(name)) throw new Error('bad image name');
  const res = await apiFetch(`/v1/images/${name}`);
  if (!res.ok) throw new Error(`image ${res.status}`);
  return URL.createObjectURL(await res.blob());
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
