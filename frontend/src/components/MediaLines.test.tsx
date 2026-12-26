import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MediaLines } from './MediaLines';

describe('model picker lines for pictures and videos', () => {
  it('names both models and whether each runs', () => {
    const html = renderToStaticMarkup(
      <MediaLines
        media={{
          image: { model: 'Z-Image', running: true, available: true },
          video: { model: 'Wan', running: false, available: true },
        }}
      />,
    );
    expect(html).toContain('Pictures: Z-Image (running)');
    expect(html).toContain('Videos: Wan (not loaded)');
  });

  it('shows only the entries that exist', () => {
    const only = renderToStaticMarkup(
      <MediaLines media={{ image: { model: 'Z', running: true, available: true } }} />,
    );
    expect(only).toContain('Pictures: Z');
    expect(only).not.toContain('Videos');
  });

  it('shows nothing without a media block', () => {
    expect(renderToStaticMarkup(<MediaLines media={null} />)).toBe('');
  });
});
