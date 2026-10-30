import { describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_DOCUMENT_INSTRUCTION,
  DEFAULT_RECORDING_INSTRUCTION,
  TRANSCRIBING_STATUS,
  classifyFile,
  composeMessage,
  estimateTokens,
  exceedsPasteLimit,
  readAttachment,
  type Attachment,
} from './attachments';

const doc: Attachment = { name: 'report.pdf', kind: 'document', text: 'Body of the report.' };
const rec: Attachment = { name: 'meeting.m4a', kind: 'recording', text: 'We decided X.' };

describe('classifyFile', () => {
  it('names every supported extension, case-insensitively', () => {
    const docs = ['a.pdf', 'a.DOCX', 'a.txt', 'a.md'];
    const recs = ['a.mp3', 'a.M4A', 'a.wav', 'a.ogg', 'a.webm'];
    expect(docs.map(classifyFile)).toEqual(docs.map(() => 'document'));
    expect(recs.map(classifyFile)).toEqual(recs.map(() => 'recording'));
  });

  it('refuses anything else', () => {
    expect(['a.exe', 'noext', 'a.pdf.zip', ''].map(classifyFile)).toEqual([null, null, null, null]);
  });
});

describe('composeMessage', () => {
  it('puts the instruction, a --- line, then the text', () => {
    expect(composeMessage('Translate it', doc)).toBe('Translate it\n\n---\n\nBody of the report.');
  });

  it('an empty instruction becomes the default for the kind', () => {
    expect(composeMessage('  ', doc)).toBe(`${DEFAULT_DOCUMENT_INSTRUCTION}\n\n---\n\nBody of the report.`);
    expect(composeMessage('', rec)).toBe(`${DEFAULT_RECORDING_INSTRUCTION}\n\n---\n\nWe decided X.`);
    expect(DEFAULT_DOCUMENT_INSTRUCTION).toBe('Summarise this document.');
    expect(DEFAULT_RECORDING_INSTRUCTION).toContain('Write the minutes of this meeting');
  });

  it('without an attachment the typed text goes as typed', () => {
    expect(composeMessage('  hello ', null)).toBe('hello');
    expect(composeMessage('', null)).toBe('');
  });
});

describe('readAttachment', () => {
  const deps = () => ({
    extract: vi.fn(async () => ({ text: 'extracted' })),
    transcribe: vi.fn(async () => ({ text: 'transcript' })),
    onStatus: vi.fn(),
  });

  it('a recording is transcribed under a visible status that is cleared after', async () => {
    const d = deps();
    const file = new File(['x'], 'meeting.mp3');
    const out = await readAttachment(file, d);
    expect(out).toEqual({ name: 'meeting.mp3', kind: 'recording', text: 'transcript' });
    expect(d.transcribe).toHaveBeenCalledWith(file);
    expect(d.extract).not.toHaveBeenCalled();
    expect(d.onStatus.mock.calls.map((c) => c[0])).toEqual([TRANSCRIBING_STATUS, null]);
    expect(TRANSCRIBING_STATUS).toBe('Transcribing the recording…');
  });

  it('a document goes through the extractor', async () => {
    const d = deps();
    const out = await readAttachment(new File(['x'], 'a.docx'), d);
    expect(out.text).toBe('extracted');
    expect(d.transcribe).not.toHaveBeenCalled();
  });

  it('an unsupported file is refused before any call', async () => {
    const d = deps();
    await expect(readAttachment(new File(['x'], 'a.exe'), d)).rejects.toThrow(/Cannot attach a\.exe/);
    expect(d.extract).not.toHaveBeenCalled();
    expect(d.onStatus).not.toHaveBeenCalled();
  });

  it('a failed transcription still clears the status', async () => {
    const d = deps();
    d.transcribe.mockRejectedValue(new Error('no speech backend'));
    await expect(readAttachment(new File(['x'], 'a.wav'), d)).rejects.toThrow('no speech backend');
    expect(d.onStatus).toHaveBeenLastCalledWith(null);
  });

  it('an empty text is an error, not a blank attachment', async () => {
    const d = deps();
    d.extract.mockResolvedValue({ text: '  \n' });
    await expect(readAttachment(new File(['x'], 'a.txt'), d)).rejects.toThrow(/Nothing could be read/);
  });
});

describe('paste limit', () => {
  it('counts a token as 3.5 characters', () => {
    expect(estimateTokens('x'.repeat(7))).toBe(2);
    expect(estimateTokens('x'.repeat(8))).toBe(3);
  });

  it('the hint starts just past the limit, not at it', () => {
    const limit = 6000;
    expect(exceedsPasteLimit('x'.repeat(21000), limit)).toBe(false);
    expect(exceedsPasteLimit('x'.repeat(21001), limit)).toBe(true);
  });

  it('a limit of zero turns the hint off', () => {
    expect(exceedsPasteLimit('x'.repeat(100000), 0)).toBe(false);
  });
});
