import { describe, expect, it } from 'vitest';
import { carryPictures, keepPictures, picturesOf, takeCarried, withPictures } from './pictures';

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
