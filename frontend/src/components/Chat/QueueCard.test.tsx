import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { QueueCard } from './QueueCard';

const html = (queue: Parameters<typeof QueueCard>[0]['queue'], lang: 'en' | 'fr' = 'en') =>
  renderToStaticMarkup(<QueueCard queue={queue} owner="Ana" lang={lang} />);

describe('QueueCard', () => {
  it('shows the line and the owner as the reason', () => {
    const h = html({ ahead: 2, owner_requests: 1, friend_answered: false, friends_ahead: 1 });
    expect(h).toContain('In line — 2 ahead of you');
    expect(h).toContain('Ana is using the model');
    expect(h).not.toContain('friend before');
  });
  it('says next at the front, with another friend as the reason', () => {
    const h = html({ ahead: 0, owner_requests: 0, friend_answered: true, friends_ahead: 0 });
    expect(h).toContain('You’re next');
    expect(h).toContain('Answering another friend');
  });
  it('counts friends before you, in French', () => {
    const h = html({ ahead: 2, owner_requests: 0, friend_answered: false, friends_ahead: 2 }, 'fr');
    expect(h).toContain('En file d’attente — 2 devant vous');
    expect(h).toContain('2 amis avant vous');
  });
  it('shows only the title from a door without detail', () => {
    const h = html({ ahead: 1 });
    expect(h).toContain('In line — 1 ahead of you');
    expect(h).not.toContain('text-xs mt-0.5');
  });
});
