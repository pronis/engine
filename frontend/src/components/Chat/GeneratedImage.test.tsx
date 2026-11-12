import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', () => ({ apiFetch: vi.fn() }));

import { apiFetch } from '../../lib/api';
import { ToolCallCard } from './ToolCallCard';
import { GeneratedImageView, fetchImageUrl, savePicture } from './GeneratedImage';

const NAME = 'a'.repeat(32) + '.png';

afterEach(() => vi.restoreAllMocks());

describe('generated image', () => {
  it('fetches the engine route and hands back a blob url', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(new Blob(['png']), { status: 200 }));
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:made', revokeObjectURL: () => {} });
    expect(await fetchImageUrl(NAME)).toBe('blob:made');
    expect(apiFetch).toHaveBeenCalledWith(`/v1/images/${NAME}`);
  });

  it('never requests a name the route would not serve', async () => {
    vi.mocked(apiFetch).mockClear();
    await expect(fetchImageUrl('../config.toml')).rejects.toThrow();
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('a missing file reads as an error, not a broken image', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response('', { status: 404 }));
    await expect(fetchImageUrl('c'.repeat(32) + '.png')).rejects.toThrow('image 404');
  });

  it('a picture shown once still shows with the engine out of reach', async () => {
    const name = 'b'.repeat(32) + '.png';
    vi.mocked(apiFetch).mockResolvedValue(new Response(new Blob(['png'], { type: 'image/png' }), { status: 200 }));
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:made', revokeObjectURL: () => {} });
    expect(await fetchImageUrl(name)).toBe('blob:made');
    vi.mocked(apiFetch).mockResolvedValue(new Response('', { status: 502 }));
    expect(await fetchImageUrl(name)).toBe('data:image/png;base64,cG5n');
  });

  it('a shown picture goes to the phone gallery as the PNG it is', async () => {
    const name = 'd'.repeat(32) + '.png';
    const save = vi.fn(() => true);
    vi.stubGlobal('window', { HaiGallery: { save } });
    expect(await savePicture(name)).toBe(null); // not shown yet: nothing to save
    vi.mocked(apiFetch).mockResolvedValue(new Response(new Blob(['png'], { type: 'image/png' }), { status: 200 }));
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:made', revokeObjectURL: () => {} });
    await fetchImageUrl(name);
    expect(await savePicture(name)).toBe('gallery');
    expect(save).toHaveBeenCalledWith('data:image/png;base64,cG5n', name);
    vi.unstubAllGlobals();
  });

  it('shows the picture, a loading line, or the gone line', () => {
    expect(renderToStaticMarkup(<GeneratedImageView url="blob:x" failed={false} />)).toContain('<img src="blob:x"');
    expect(renderToStaticMarkup(<GeneratedImageView url="blob:x" failed={false} name={NAME} />)).toContain('Save picture');
    expect(renderToStaticMarkup(<GeneratedImageView url={null} failed={false} />)).toContain('Loading');
    expect(renderToStaticMarkup(<GeneratedImageView url={null} failed />)).toContain('no longer available');
  });

  it('a tool call that carries an image renders the image beside the card', () => {
    const html = renderToStaticMarkup(
      <ToolCallCard toolCall={{ id: '1', tool: 'image_generate', arguments: '{}', status: 'success', image: NAME }} />,
    );
    expect(html).toContain('Loading the image');
    const plain = renderToStaticMarkup(
      <ToolCallCard toolCall={{ id: '2', tool: 'calculator', arguments: '{}', status: 'success' }} />,
    );
    expect(plain).not.toContain('Loading the image');
  });
});
