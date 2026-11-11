// Documents, meeting recordings and pictures attached to a chat message. A
// document is read to text by the engine, a recording is transcribed; either
// way the text rides in the message after a `---` line, which the server's
// long-input reader takes as the border between the instruction and the
// documents. A picture is not text: it goes beside the message (`pictures.ts`).

export const DOCUMENT_EXTENSIONS = ['pdf', 'docx', 'txt', 'md'] as const;
export const RECORDING_EXTENSIONS = ['mp3', 'm4a', 'wav', 'ogg', 'webm'] as const;
// What every WebView the app runs in (WebKitGTK, WebView2, Android) decodes.
export const PICTURE_EXTENSIONS = ['jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp'] as const;
const ALL_EXTENSIONS = [...DOCUMENT_EXTENSIONS, ...RECORDING_EXTENSIONS, ...PICTURE_EXTENSIONS];

// English only: the app has no i18n layer yet.
export const DEFAULT_DOCUMENT_INSTRUCTION = 'Summarise this document.';
export const DEFAULT_DOCUMENTS_INSTRUCTION = 'Summarise each document.';
export const DEFAULT_PICTURE_INSTRUCTION = 'Describe this picture.';
export const DEFAULT_PICTURES_INSTRUCTION = 'Describe each picture.';
export const DEFAULT_RECORDING_INSTRUCTION =
  'Write the minutes of this meeting: decisions, actions with owner and deadline, open questions. Quote figures and names exactly as said.';
export const TRANSCRIBING_STATUS = 'Transcribing the recording…';
export const READING_DOCUMENT_STATUS = 'Reading the document…';
export const READING_PICTURE_STATUS = 'Preparing the picture…';
// A vision model reads a few pictures well; the door's 4 MB body cap holds about this many.
export const MAX_PICTURES = 4;

export type AttachmentKind = 'document' | 'recording' | 'picture';

export interface Attachment {
  name: string;
  kind: AttachmentKind;
  /** a document's or recording's text; empty for a picture */
  text: string;
  /** a picture as a `data:image/jpeg;base64,` URL */
  url?: string;
}

export const ATTACH_ACCEPT = ALL_EXTENSIONS.map((e) => `.${e}`).join(',');

export function classifyFile(name: string): AttachmentKind | null {
  const ext = name.includes('.') ? name.split('.').pop()!.toLowerCase() : '';
  if ((DOCUMENT_EXTENSIONS as readonly string[]).includes(ext)) return 'document';
  if ((RECORDING_EXTENSIONS as readonly string[]).includes(ext)) return 'recording';
  if ((PICTURE_EXTENSIONS as readonly string[]).includes(ext)) return 'picture';
  return null;
}

export interface AttachmentDeps {
  extract: (file: File) => Promise<{ text: string }>;
  transcribe: (file: File) => Promise<{ text: string }>;
  /** a picture as a data URL, made small enough to send */
  shrink: (file: File) => Promise<string>;
  onStatus: (status: string | null) => void;
}

// Turn a dropped or picked file into an attachment. The status callback is
// cleared in every outcome so a failure never leaves "Transcribing…" up.
export async function readAttachment(file: File, deps: AttachmentDeps): Promise<Attachment> {
  const kind = classifyFile(file.name);
  if (!kind) {
    throw new Error(`Cannot attach ${file.name}: use ${ALL_EXTENSIONS.join(', ')}.`);
  }
  if (kind === 'picture') {
    deps.onStatus(READING_PICTURE_STATUS);
    try {
      return { name: file.name, kind, text: '', url: await deps.shrink(file) };
    } catch {
      throw new Error(`${file.name} could not be opened as a picture.`);
    } finally {
      deps.onStatus(null);
    }
  }
  deps.onStatus(kind === 'recording' ? TRANSCRIBING_STATUS : READING_DOCUMENT_STATUS);
  try {
    const { text } = await (kind === 'recording' ? deps.transcribe(file) : deps.extract(file));
    if (!text.trim()) throw new Error(`Nothing could be read from ${file.name}.`);
    return { name: file.name, kind, text };
  } finally {
    deps.onStatus(null);
  }
}

// Attaching a file whose name is already attached replaces that one (an
// edited version picked again), otherwise it joins the end of the list.
export function addAttachment(list: Attachment[], attachment: Attachment): Attachment[] {
  const i = list.findIndex((a) => a.name === attachment.name);
  return i < 0 ? [...list, attachment] : list.map((a, j) => (j === i ? attachment : a));
}

export function removeAttachment(list: Attachment[], name: string): Attachment[] {
  return list.filter((a) => a.name !== name);
}

// What is sent: the typed instruction (or the default for what is attached), a
// `---` line, then one block per file, each opening on a `--- <file name>` line
// so the engine can read, and later re-read, each document by its name. Without
// documents the typed text goes as it is; pictures go beside it, never in it.
export function composeMessage(typed: string, attachments: Attachment[]): string {
  const instruction = typed.trim();
  if (!attachments.length) return instruction;
  const texts = attachments.filter((a) => a.kind !== 'picture');
  const lead =
    instruction ||
    (!texts.length
      ? attachments.length > 1
        ? DEFAULT_PICTURES_INSTRUCTION
        : DEFAULT_PICTURE_INSTRUCTION
      : texts.every((a) => a.kind === 'recording')
        ? DEFAULT_RECORDING_INSTRUCTION
        : texts.length > 1
          ? DEFAULT_DOCUMENTS_INSTRUCTION
          : DEFAULT_DOCUMENT_INSTRUCTION);
  if (!texts.length) return lead;
  const blocks = texts.map((a) => `--- ${a.name}\n\n${a.text}`);
  return `${lead}\n\n---\n\n${blocks.join('\n\n')}`;
}

// The server counts a token as 3.5 characters; the hint uses the same rule.
export const CHARS_PER_TOKEN = 3.5;
export const DEFAULT_PASTE_LIMIT_TOKENS = 6000;

export function estimateTokens(text: string): number {
  return Math.ceil(text.length / CHARS_PER_TOKEN);
}

export function exceedsPasteLimit(text: string, limitTokens: number): boolean {
  return limitTokens > 0 && estimateTokens(text) > limitTokens;
}

// Editing a sent message changes only what was typed: the attached documents
// (everything from the first `--- <file name>` block on) are kept as they were.
const ATTACHED = '\n\n---\n\n--- ';

export function splitComposed(content: string): { typed: string; attached: string } {
  const at = content.indexOf(ATTACHED);
  return at < 0
    ? { typed: content, attached: '' }
    : { typed: content.slice(0, at), attached: content.slice(at) };
}

// Deep Research sends only the typed question, never the conversation or its
// documents: a follow-up ("redo the comparison") or a message with documents goes
// to the chat instead, whose agent sees both and can still call `research`.
export function deepResearchFits(content: string, earlierMessages: number): boolean {
  return earlierMessages === 0 && !splitComposed(content).attached;
}

// The file names of a sent message, read back from its text, for messages
// stored without `attachmentNames`. shortcut: a document line that itself reads
// `--- text` after a blank line adds a false name; the names stored on new
// messages are exact, so this only ever serves old history.
export function attachedNames(content: string): string[] {
  const { attached } = splitComposed(content);
  return [...attached.matchAll(/\n\n--- (.+)/g)].map((m) => m[1].trim());
}
