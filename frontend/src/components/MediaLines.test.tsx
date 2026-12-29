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

  it('says so when the box has no video model, and "not loaded" only for a named one', () => {
    const html = renderToStaticMarkup(
      <MediaLines media={{ video: { model: '', running: false, available: false } }} />,
    );
    expect(html).toContain('Videos: no video model on the box');
    expect(html).not.toContain('not loaded');
  });

  it('shows nothing without a media block', () => {
    expect(renderToStaticMarkup(<MediaLines media={null} />)).toBe('');
  });
});
