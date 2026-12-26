import { useEffect, useState } from 'react';
import { apiFetch } from '../../lib/api';

// The names the engine's video route serves; anything else is never requested.
const VIDEO_NAME = /^[0-9a-f]{32}\.mp4$/;

/**
 * The made video as a blob URL from the engine's route. The fetch carries the engine's
 * own auth, which a <video src> cannot. Unlike pictures it is not copied onto the
 * device: a clip is megabytes.
 */
export async function fetchVideoUrl(name: string): Promise<string> {
  if (!VIDEO_NAME.test(name)) throw new Error('bad video name');
  const res = await apiFetch(`/v1/videos/${name}`);
  if (!res.ok) throw new Error(`video ${res.status}`);
  return URL.createObjectURL(await res.blob());
}

export function GeneratedVideoView({ url, failed }: { url: string | null; failed: boolean }) {
  if (failed) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The video is no longer available.</div>;
  }
  if (!url) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the video…</div>;
  }
  return <video src={url} controls playsInline preload="metadata" data-generated-video className="rounded-md" style={{ maxWidth: '100%', maxHeight: 512 }} />;
}

export function GeneratedVideo({ name }: { name: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let made: string | null = null;
    let live = true;
    fetchVideoUrl(name).then(
      (u) => (live ? ((made = u), setUrl(u)) : URL.revokeObjectURL(u)),
      () => live && setFailed(true),
    );
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [name]);
  return <GeneratedVideoView url={url} failed={failed} />;
}
