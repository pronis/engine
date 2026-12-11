import { describe, expect, it } from 'vitest';
import { adoptUrlToken } from './url-token';

class MemoryStorage {
  store = new Map<string, string>();
  getItem(k: string): string | null {
    return this.store.has(k) ? (this.store.get(k) as string) : null;
  }
  setItem(k: string, v: string): void {
    this.store.set(k, String(v));
  }
}

describe('a token handed in the page address', () => {
  it('becomes the saved API key, keeps the other settings, and leaves the address', () => {
    const storage = new MemoryStorage();
    storage.setItem('openjarvis-settings', JSON.stringify({ theme: 'dark', apiKey: 'old' }));
    const replaced: string[] = [];
    adoptUrlToken('http://127.0.0.1:8000/chat?token=abc&x=1#h', storage, (url) => replaced.push(url));
    expect(JSON.parse(storage.getItem('openjarvis-settings')!)).toEqual({ theme: 'dark', apiKey: 'abc' });
    expect(replaced).toEqual(['/chat?x=1#h']);
  });

  it('writes nothing and leaves the address alone when there is no token', () => {
    const storage = new MemoryStorage();
    const replaced: string[] = [];
    adoptUrlToken('http://127.0.0.1:8000/', storage, (url) => replaced.push(url));
    expect(storage.store.size).toBe(0);
    expect(replaced).toEqual([]);
  });

  it('keeps a handed model as the page\'s model and takes it out of the address', () => {
    const storage = new MemoryStorage();
    storage.setItem('openjarvis-settings', JSON.stringify({ theme: 'dark' }));
    const replaced: string[] = [];
    adoptUrlToken('http://127.0.0.1:8000/?token=abc&model=shared%2Fhai%2Flocal', storage, (url) => replaced.push(url));
    expect(JSON.parse(storage.getItem('openjarvis-settings')!)).toEqual({
      theme: 'dark', apiKey: 'abc', defaultModel: 'shared/hai/local', handedModel: 'shared/hai/local',
    });
    expect(replaced).toEqual(['/']);
  });

  it('replaces unreadable saved settings with just the key rather than failing', () => {
    const storage = new MemoryStorage();
    storage.setItem('openjarvis-settings', '{not json');
    adoptUrlToken('http://127.0.0.1:8000/?token=abc', storage, () => {});
    expect(JSON.parse(storage.getItem('openjarvis-settings')!)).toEqual({ apiKey: 'abc' });
  });
});
