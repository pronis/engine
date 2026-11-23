import { describe, expect, it, vi } from 'vitest';

vi.mock('../lib/store', () => ({ useAppStore: () => undefined }));
import { fitsHere } from './CommandPalette';

describe('download catalogue fits this computer', () => {
  it('hides a model whose download is bigger than the memory a model gets', () => {
    expect(fitsHere('~81 GB', 9.6)).toBe(false);
    expect(fitsHere('~6.6 GB', 9.6)).toBe(true);
    expect(fitsHere('~17 GB', 9.6)).toBe(false);
  });

  it('hides nothing when the engine does not say', () => {
    expect(fitsHere('~81 GB', undefined)).toBe(true);
    expect(fitsHere('~81 GB', 0)).toBe(true);
  });
});
