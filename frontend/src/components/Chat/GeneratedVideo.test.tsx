import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', () => ({ apiFetch: vi.fn() }));

import { apiFetch } from '../../lib/api';
import { ToolCallCard } from './ToolCallCard';
import { GeneratedVideoView, fetchVideoUrl } from './GeneratedVideo';

const NAME = 'a'.repeat(32) + '.mp4';

afterEach(() => vi.restoreAllMocks());

describe('generated video', () => {
  it('fetches the engine route and hands back a blob url', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(new Blob(['mp4']), { status: 200 }));
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:made', revokeObjectURL: () => {} });
    expect(await fetchVideoUrl(NAME)).toBe('blob:made');
    expect(apiFetch).toHaveBeenCalledWith(`/v1/videos/${NAME}`);
  });

  it('never requests a name the route would not serve', async () => {
    vi.mocked(apiFetch).mockClear();
    await expect(fetchVideoUrl('../config.toml')).rejects.toThrow();
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('a missing file reads as an error', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response('', { status: 404 }));
    await expect(fetchVideoUrl('c'.repeat(32) + '.mp4')).rejects.toThrow('video 404');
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
