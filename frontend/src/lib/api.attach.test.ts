import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(k: string) { return this.store.get(k) ?? null; }
  setItem(k: string, v: string) { this.store.set(k, String(v)); }
  removeItem(k: string) { this.store.delete(k); }
}

const fetchMock = vi.fn<typeof fetch>();
const invokeMock = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: unknown[]) => invokeMock(...a) }));

beforeEach(() => {
  vi.resetModules();
  fetchMock.mockReset();
  invokeMock.mockReset();
  globalThis.fetch = fetchMock;
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = new MemoryStorage();
  localStorage.setItem('openjarvis-settings', JSON.stringify({ apiUrl: 'http://x', apiKey: 'k' }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
});

describe('extractDocumentText', () => {
  it('posts the file to the extract route with the auth header', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ filename: 'a.pdf', text: 'T', chars: 1 })));
    const { extractDocumentText } = await import('./api');
    const out = await extractDocumentText(new File(['x'], 'a.pdf'));
    expect(out.text).toBe('T');
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe('http://x/v1/connectors/upload/extract');
    expect((init!.headers as Record<string, string>).Authorization).toBe('Bearer k');
    expect((init!.body as FormData).get('file')).toBeInstanceOf(File);
  });

  it('shows the server detail on a refusal', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: 'File too large' }), { status: 413 }));
    const { extractDocumentText } = await import('./api');
    await expect(extractDocumentText(new File(['x'], 'a.pdf'))).rejects.toThrow('File too large');
  });
});

describe('transcribeAudio', () => {
  it('the browser path sends the file name and has a long timeout', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ text: 'hi' })));
    const timeout = vi.spyOn(AbortSignal, 'timeout');
    const { transcribeAudio, TRANSCRIBE_TIMEOUT_MS } = await import('./api');
    await transcribeAudio(new Blob(['x'], { type: 'audio/mpeg' }), 'meeting.mp3');
    expect(TRANSCRIBE_TIMEOUT_MS).toBeGreaterThanOrEqual(2 * 60 * 60 * 1000);
    expect(timeout).toHaveBeenCalledWith(TRANSCRIBE_TIMEOUT_MS);
    expect(((fetchMock.mock.calls[0][1]!.body as FormData).get('file') as File).name).toBe('meeting.mp3');
  });

  it('the desktop path sends raw bytes with the real mime and an ASCII name, never a number array', async () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} });
    invokeMock.mockResolvedValue({ text: 'hi' });
    const { transcribeAudio } = await import('./api');
    await transcribeAudio(new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mp4' }), 'réunion.m4a');
    const [cmd, body, opts] = invokeMock.mock.calls[0];
    expect(cmd).toBe('transcribe_audio');
    expect(body).toBeInstanceOf(Uint8Array);
    expect(Array.from(body)).toEqual([1, 2, 3]);
    expect(opts.headers).toEqual({ 'x-api-url': 'http://x', 'x-filename': 'r_union.m4a', 'x-mime': 'audio/mp4', 'x-options': '{"apiKey":"k"}' });
  });
});
