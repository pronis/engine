import { useEffect, useState } from 'react';
import { apiFetch } from '../../lib/api';
import { asDataUrl, saveFile, type Saved } from '../../lib/save-file';
import { phoneGallery, pictureFileName, SaveButton } from './GeneratedImage';

// The names the engine's video route serves; anything else is never requested.
const VIDEO_NAME = /^[0-9a-f]{32}\.mp4$/;

/**
 * The made video from the engine's route, shown through a blob URL. The fetch carries the engine's
 * own auth, which a <video src> cannot. Unlike pictures it is not copied onto the
 * device: a clip is megabytes.
 */
export async function fetchVideo(name: string): Promise<Blob> {
  if (!VIDEO_NAME.test(name)) throw new Error('bad video name');
  const res = await apiFetch(`/v1/videos/${name}`);
  if (!res.ok) throw new Error(`video ${res.status}`);
  return new Blob([await res.blob()], { type: 'video/mp4' });
}

/** Saves the shown video: into the phone's gallery through the Android app's bridge, else as any made file is saved. */
export async function saveVideo(video: Blob, name: string, prompt?: string): Promise<'gallery' | Saved> {
  const fileName = pictureFileName(name, prompt);
  const gallery = phoneGallery();
  if (gallery) return gallery.save(await asDataUrl(video), fileName) ? 'gallery' : null;
  return saveFile(video, fileName);
}

export function GeneratedVideoView({ url, failed, save }: { url: string | null; failed: boolean; save?: () => Promise<'gallery' | Saved> }) {
  if (failed) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The video is no longer available.</div>;
  }
  if (!url) {
    return <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the video…</div>;
  }
  // The player's own Download does nothing in the phone and desktop apps, so the button below replaces it.
  return (
    <div>
      <video src={url} controls controlsList="nodownload" playsInline preload="metadata" data-generated-video className="rounded-md" style={{ maxWidth: '100%', maxHeight: 512 }} />
      {save && <SaveButton what="video" folder="Movies" save={save} />}
    </div>
  );
}

export function GeneratedVideo({ name, prompt }: { name: string; prompt?: string }) {
  const [shown, setShown] = useState<{ url: string; video: Blob } | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let made: string | null = null;
    let live = true;
    fetchVideo(name).then(
      (video) => {
        if (!live) return;
        made = URL.createObjectURL(video);
        setShown({ url: made, video });
      },
      () => live && setFailed(true),
    );
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [name]);
  return <GeneratedVideoView url={shown?.url ?? null} failed={failed} save={shown ? () => saveVideo(shown.video, name, prompt) : undefined} />;
}
