import { describe, expect, it, vi } from 'vitest';
import { carryPictures, keepPictures, picturesOf, setPictureStore, takeCarried, withPictures } from './pictures';
import type { Picture, PictureStore } from './pictures';

const url = (n: number) => `data:image/jpeg;base64,${'a'.repeat(n)}`;

describe('pictures', () => {
  it('go beside the text of the message they were sent with', () => {
    keepPictures('u1', [{ name: 'r.jpg', url: url(4) }]);
    const sent = withPictures([
      { id: 'u1', role: 'user', content: 'total?' },
      { id: 'a1', role: 'assistant', content: '12 euros' },
    ]);
    expect(sent).toEqual([
      { role: 'user', content: 'total?', images: [url(4)] },
      { role: 'assistant', content: '12 euros' },
    ]);
  });

  it('newest first while they fit the budget; older ones are left out', () => {
    keepPictures('old', [{ name: 'o.jpg', url: url(60) }]);
    keepPictures('new', [{ name: 'n.jpg', url: url(60) }]);
    const sent = withPictures(
      [
        { id: 'old', role: 'user', content: 'a' },
        { id: 'new', role: 'user', content: 'b' },
      ],
      100,
    );
    expect(sent.map((m) => m.images?.length ?? 0)).toEqual([0, 1]);
    expect(sent[1].images).toEqual([url(60)]);
  });

  it('an edited message carries its pictures to the next send, once', () => {
    keepPictures('e1', [{ name: 'x.png', url: url(2) }]);
    carryPictures(['e1', 'none']);
    expect(takeCarried()).toEqual(picturesOf('e1'));
    expect(takeCarried()).toEqual([]);
  });
});

describe('stored pictures', () => {
  it('come back after a restart, and those of deleted chats are dropped', async () => {
    const saved = new Map<string, Picture[]>();
    const store: PictureStore = {
      put: async (id, p) => void saved.set(id, p),
      all: async () => [...saved],
      remove: async (ids) => ids.forEach((id) => saved.delete(id)),
    };
    setPictureStore(store);
    keepPictures('kept', [{ name: 'k.jpg', url: url(3) }]);
    keepPictures('gone', [{ name: 'g.jpg', url: url(3) }]);
    await Promise.resolve();
    expect([...saved.keys()]).toEqual(['kept', 'gone']);

    // A fresh module is the app after a restart: memory empty, the store full.
    vi.resetModules();
    const after = await import('./pictures');
    after.setPictureStore(store);
    let shown = 0;
    after.subscribePictures(() => shown++);
    expect(after.picturesOf('kept')).toEqual([]);
    await after.loadPictures(new Set(['kept']));
    expect(after.picturesOf('kept')).toEqual([{ name: 'k.jpg', url: url(3) }]);
    expect(after.picturesOf('gone')).toEqual([]);
    expect([...saved.keys()]).toEqual(['kept']);
    expect(shown).toBe(1);
  });
});

describe('pictures for a video', () => {
  // video_generate numbers the request's pictures oldest first (server/chat_pictures.py);
  // the Video chip changes none of what is sent, so a picture from an earlier message
  // and one attached now both reach the engine in conversation order.
  it('an earlier picture and the one attached now go in order, whatever chip is on', () => {
    keepPictures('v1', [{ name: 'a.jpg', url: url(5) }]);
    keepPictures('v2', [{ name: 'b.jpg', url: url(6) }]);
    const sent = withPictures([
      { id: 'v1', role: 'user', content: 'a boat' },
      { id: 'va', role: 'assistant', content: 'Nice boat.' },
      { id: 'v2', role: 'user', content: 'make it sail' },
    ]);
    expect(sent.flatMap((m) => m.images ?? [])).toEqual([url(5), url(6)]);
  });
});
