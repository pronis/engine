import { describe, expect, it } from 'vitest';
import { parseMedia, videoAvailable } from './media';

const entry = (available: boolean) => ({ model: 'm', running: true, available });

describe('media block of the models listing', () => {
  it('video is available only when the door says so', () => {
    expect(videoAvailable({ image: entry(true), video: entry(true) })).toBe(true);
    expect(videoAvailable({ image: entry(true), video: entry(false) })).toBe(false);
    expect(videoAvailable({ image: entry(true) })).toBe(false);
    expect(videoAvailable(null)).toBe(false);
  });

  it('an older door has no media key', () => {
    expect(parseMedia({ object: 'list', data: [] })).toBeNull();
    expect(parseMedia(null)).toBeNull();
    expect(parseMedia({ media: 'nope' })).toBeNull();
  });

  it('keeps well-formed entries and drops malformed ones', () => {
    const media = parseMedia({
      media: {
        image: { model: 'Z', running: true, available: true },
        video: { model: 5, running: false, available: true },
      },
    });
    expect(media).toEqual({ image: { model: 'Z', running: true, available: true } });
  });
});
