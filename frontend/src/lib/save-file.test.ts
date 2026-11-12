import { afterEach, describe, expect, it, vi } from 'vitest';

const invoke = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke }));

import { fileName, saveFile } from './save-file';

const DOC = new Blob(['# Hi'], { type: 'text/markdown' });

afterEach(() => { vi.unstubAllGlobals(); invoke.mockReset(); });

describe('saving a file the chat made', () => {
  it('goes to the phone Downloads through the Android bridge, as a data URL', async () => {
    const save = vi.fn(() => true);
    vi.stubGlobal('window', { HaiFiles: { save }, __TAURI_INTERNALS__: {} });
    // The engine serves Markdown as "text/markdown; charset=utf-8": the bridge gets the bare type.
    expect(await saveFile(new Blob(['# Hi'], { type: 'text/markdown; charset=utf-8' }), 'Notes.md')).toBe('downloads');
    expect(save).toHaveBeenCalledWith('data:text/markdown;base64,IyBIaQ==', 'Notes.md', 'text/markdown');
    expect(invoke).not.toHaveBeenCalled();
  });

  it('opens the save dialog in the desktop app and says when it was cancelled', async () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    invoke.mockResolvedValueOnce('/home/x/Notes.md').mockResolvedValueOnce(null);
    expect(await saveFile(DOC, 'Notes.md')).toBe('saved');
    expect(invoke).toHaveBeenCalledWith('save_file_as', { name: 'Notes.md', bytes: [35, 32, 72, 105] });
    expect(await saveFile(DOC, 'Notes.md')).toBe('cancelled');
  });

  it('a failed bridge or dialog reads as not saved, never as saved', async () => {
    vi.stubGlobal('window', { HaiFiles: { save: () => false } });
    expect(await saveFile(DOC, 'a.md')).toBe(null);
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    invoke.mockRejectedValueOnce(new Error('disk full'));
    expect(await saveFile(DOC, 'a.md')).toBe(null);
  });

  it('names the file from the title, never with a path in it', () => {
    expect(fileName('Lettre à Marie', 'docx')).toBe('Lettre à Marie.docx');
    expect(fileName('../a/b: c?', 'pdf')).toBe('ab c.pdf');
    expect(fileName('  ', 'md')).toBe('document.md');
  });
});
