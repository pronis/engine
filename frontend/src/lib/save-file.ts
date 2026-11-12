/**
 * Saving a file the chat made (a document, a picture) on the device the person holds.
 * Android: the app's bridge writes it into Downloads. Desktop app: the shell's save
 * dialog (`save_file_as`), since WebKitGTK drops an `<a download>`. A plain browser:
 * the download link.
 */

export type Saved = 'downloads' | 'saved' | 'download' | 'cancelled' | null;

type Files = { save(dataUrl: string, name: string, mime: string): boolean };

export async function asDataUrl(blob: Blob, fallbackType = 'application/octet-stream'): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return `data:${blob.type || fallbackType};base64,${btoa(s)}`;
}

/** The title as a file name every system accepts, with its extension. */
export function fileName(title: string, ext: string): string {
  const stem = title.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '').replace(/^[.\s]+/, '').replace(/\s+/g, ' ').trim().slice(0, 80);
  return `${stem || 'document'}.${ext}`;
}

export async function saveFile(blob: Blob, name: string): Promise<Saved> {
  const w = window as unknown as { HaiFiles?: Files; __TAURI_INTERNALS__?: unknown };
  if (w.HaiFiles) {
    // The bridge checks the bare type: drop "; charset=…".
    const mime = blob.type.split(';')[0].trim() || 'application/octet-stream';
    return w.HaiFiles.save(await asDataUrl(new Blob([blob], { type: mime })), name, mime) ? 'downloads' : null;
  }
  if (w.__TAURI_INTERNALS__) {
    try {
      const { invoke } = await import('@tauri-apps/api/core');
      const bytes = Array.from(new Uint8Array(await blob.arrayBuffer()));
      return (await invoke<string | null>('save_file_as', { name, bytes })) ? 'saved' : 'cancelled';
    } catch {
      return null;
    }
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return 'download';
}
