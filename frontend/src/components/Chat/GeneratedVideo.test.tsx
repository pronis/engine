import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', () => ({ apiFetch: vi.fn() }));

import { apiFetch } from '../../lib/api';
import { ToolCallCard } from './ToolCallCard';
import { GeneratedVideoView, fetchVideo, saveVideo } from './GeneratedVideo';

const NAME = 'a'.repeat(32) + '.mp4';

afterEach(() => vi.restoreAllMocks());

describe('generated video', () => {
  it('fetches the engine route and hands back the video', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(new Blob(['mp4']), { status: 200 }));
    const video = await fetchVideo(NAME);
    expect([video.type, await video.text()]).toEqual(['video/mp4', 'mp4']);
    expect(apiFetch).toHaveBeenCalledWith(`/v1/videos/${NAME}`);
  });

  it('never requests a name the route would not serve', async () => {
    vi.mocked(apiFetch).mockClear();
    await expect(fetchVideo('../config.toml')).rejects.toThrow();
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('a missing file reads as an error', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response('', { status: 404 }));
    await expect(fetchVideo('c'.repeat(32) + '.mp4')).rejects.toThrow('video 404');
  });

  it('goes to the phone gallery named after what was asked, and says so when refused', async () => {
    const save = vi.fn(() => true);
    vi.stubGlobal('window', { HaiGallery: { save } });
    const video = new Blob(['mp4'], { type: 'video/mp4' });
    expect(await saveVideo(video, NAME, 'A man walks through fire')).toBe('gallery');
    expect(save).toHaveBeenCalledWith('data:video/mp4;base64,bXA0', 'a-man-walks-through-fire-aaaaaa.mp4');
    save.mockReturnValue(false);
    expect(await saveVideo(video, NAME)).toBe(null);
    vi.unstubAllGlobals();
  });

  it('offers its own Save and hides the player download, which the apps ignore', () => {
    const html = renderToStaticMarkup(<GeneratedVideoView url="blob:x" failed={false} save={async () => null} />);
    expect(html).toContain('Save video');
    expect(html).toContain('nodownload');
  });

  it('shows a player, a loading line, or the gone line', () => {
    expect(renderToStaticMarkup(<GeneratedVideoView url="blob:x" failed={false} />)).toContain('<video');
    expect(renderToStaticMarkup(<GeneratedVideoView url="blob:x" failed={false} />)).toContain('controls');
    expect(renderToStaticMarkup(<GeneratedVideoView url={null} failed={false} />)).toContain('Loading');
    expect(renderToStaticMarkup(<GeneratedVideoView url={null} failed />)).toContain('no longer available');
  });

  it('a tool call that carries a video renders the video beside the card', () => {
    const html = renderToStaticMarkup(
      <ToolCallCard toolCall={{ id: '1', tool: 'video_generate', arguments: '{}', status: 'success', video: NAME }} />,
    );
    expect(html).toContain('Loading the video');
    const plain = renderToStaticMarkup(
      <ToolCallCard toolCall={{ id: '2', tool: 'calculator', arguments: '{}', status: 'success' }} />,
    );
    expect(plain).not.toContain('Loading the video');
  });
});
