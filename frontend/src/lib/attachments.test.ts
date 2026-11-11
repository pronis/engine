import { describe, expect, it, vi } from 'vitest';
import {
  attachedNames,
  deepResearchFits,
  DEFAULT_DOCUMENT_INSTRUCTION,
  DEFAULT_RECORDING_INSTRUCTION,
  TRANSCRIBING_STATUS,
  classifyFile,
  addAttachment,
  composeMessage,
  DEFAULT_DOCUMENTS_INSTRUCTION,
  DEFAULT_PICTURE_INSTRUCTION,
  DEFAULT_PICTURES_INSTRUCTION,
  READING_PICTURE_STATUS,
  estimateTokens,
  exceedsPasteLimit,
  readAttachment,
  removeAttachment,
  splitComposed,
  type Attachment,
} from './attachments';

const doc: Attachment = { name: 'report.pdf', kind: 'document', text: 'Body of the report.' };
const rec: Attachment = { name: 'meeting.m4a', kind: 'recording', text: 'We decided X.' };
const pic: Attachment = { name: 'receipt.jpg', kind: 'picture', text: '', url: 'data:image/jpeg;base64,aGk=' };

describe('classifyFile', () => {
  it('names every supported extension, case-insensitively', () => {
    const docs = ['a.pdf', 'a.DOCX', 'a.txt', 'a.md'];
    const recs = ['a.mp3', 'a.M4A', 'a.wav', 'a.ogg', 'a.webm'];
    expect(docs.map(classifyFile)).toEqual(docs.map(() => 'document'));
    expect(recs.map(classifyFile)).toEqual(recs.map(() => 'recording'));
    const pics = ['a.jpg', 'a.JPEG', 'a.png', 'a.webp', 'a.gif', 'a.bmp'];
    expect(pics.map(classifyFile)).toEqual(pics.map(() => 'picture'));
  });

  it('refuses anything else', () => {
    expect(['a.exe', 'noext', 'a.pdf.zip', ''].map(classifyFile)).toEqual([null, null, null, null]);
  });
});

describe('composeMessage', () => {
  it('never puts a picture in the text', () => {
    expect(composeMessage('What is the total?', [pic])).toBe('What is the total?');
    expect(composeMessage('', [pic])).toBe(DEFAULT_PICTURE_INSTRUCTION);
    expect(composeMessage('', [pic, { ...pic, name: 'b.png' }])).toBe(DEFAULT_PICTURES_INSTRUCTION);
    expect(composeMessage('', [pic, doc])).toBe(
      `${DEFAULT_DOCUMENT_INSTRUCTION}\n\n---\n\n--- report.pdf\n\nBody of the report.`,
    );
  });

  it('puts the instruction, a --- line, then the file under its name', () => {
    expect(composeMessage('Translate it', [doc])).toBe(
      'Translate it\n\n---\n\n--- report.pdf\n\nBody of the report.',
    );
  });

  it('several files go one block each, in the order attached', () => {
    const v2: Attachment = { name: 'report v2.pdf', kind: 'document', text: 'Second body.' };
    expect(composeMessage('Compare the two versions', [doc, v2])).toBe(
      'Compare the two versions\n\n---\n\n--- report.pdf\n\nBody of the report.\n\n--- report v2.pdf\n\nSecond body.',
    );
  });

  it('an empty instruction becomes the default for what is attached', () => {
    expect(composeMessage('  ', [doc])).toBe(
      `${DEFAULT_DOCUMENT_INSTRUCTION}\n\n---\n\n--- report.pdf\n\nBody of the report.`,
    );
    expect(composeMessage('', [rec])).toBe(`${DEFAULT_RECORDING_INSTRUCTION}\n\n---\n\n--- meeting.m4a\n\nWe decided X.`);
    expect(composeMessage('', [doc, rec]).startsWith(`${DEFAULT_DOCUMENTS_INSTRUCTION}\n\n---`)).toBe(true);
    expect(DEFAULT_DOCUMENT_INSTRUCTION).toBe('Summarise this document.');
    expect(DEFAULT_DOCUMENTS_INSTRUCTION).toBe('Summarise each document.');
    expect(DEFAULT_RECORDING_INSTRUCTION).toContain('Write the minutes of this meeting');
  });

  it('without an attachment the typed text goes as typed', () => {
    expect(composeMessage('  hello ', [])).toBe('hello');
    expect(composeMessage('', [])).toBe('');
  });
});

describe('splitComposed', () => {
  it('separates what was typed from the attached documents, and joins back exactly', () => {
    const v2: Attachment = { name: 'v2.pdf', kind: 'document', text: 'Two.\n\n---\n\nnot a file' };
    const sent = composeMessage('Compare them', [doc, v2]);
    const { typed, attached } = splitComposed(sent);
    expect(typed).toBe('Compare them');
    expect(attached).toBe(sent.slice('Compare them'.length));
    expect(typed + attached).toBe(sent);
  });

  it('a message without documents is all typed text, even with a --- line in it', () => {
    expect(splitComposed('a\n\n---\n\nb')).toEqual({ typed: 'a\n\n---\n\nb', attached: '' });
  });
});

describe('attachedNames', () => {
  it('reads each file name back from an old-style sent message', () => {
    const v2: Attachment = { name: 'v2.pdf', kind: 'document', text: 'Two.' };
    expect(attachedNames(composeMessage('Compare them', [doc, v2]))).toEqual([
      'report.pdf',
      'v2.pdf',
    ]);
  });

  it('a message without documents has none, even with a --- line in it', () => {
    expect(attachedNames('a\n\n---\n\nb')).toEqual([]);
    expect(attachedNames('plain')).toEqual([]);
  });
});

describe('addAttachment and removeAttachment', () => {
  it('a second file joins the list, the same name again replaces it in place', () => {
    const v2: Attachment = { name: 'report v2.pdf', kind: 'document', text: 'v2' };
    const two = addAttachment([doc], v2);
    expect(two.map((a) => a.name)).toEqual(['report.pdf', 'report v2.pdf']);
    const edited = { ...doc, text: 'edited' };
    expect(addAttachment(two, edited)).toEqual([edited, v2]);
  });

  it('removing one keeps the other', () => {
    expect(removeAttachment([doc, rec], 'report.pdf')).toEqual([rec]);
    expect(removeAttachment([doc], 'absent.pdf')).toEqual([doc]);
  });
});

describe('readAttachment', () => {
  const deps = () => ({
    extract: vi.fn(async () => ({ text: 'extracted' })),
    transcribe: vi.fn(async () => ({ text: 'transcript' })),
    shrink: vi.fn(async () => 'data:image/jpeg;base64,aGk='),
    onStatus: vi.fn(),
  });

  it('a picture is shrunk to a data URL and carries no text', async () => {
    const d = deps();
    const out = await readAttachment(new File(['x'], 'IMG_1.JPG'), d);
    expect(out).toEqual({ name: 'IMG_1.JPG', kind: 'picture', text: '', url: 'data:image/jpeg;base64,aGk=' });
    expect(d.extract).not.toHaveBeenCalled();
    expect(d.onStatus.mock.calls.map((c) => c[0])).toEqual([READING_PICTURE_STATUS, null]);
  });

  it('a picture the WebView cannot decode is named, and the status cleared', async () => {
    const d = deps();
    d.shrink.mockRejectedValue(new Error('EncodingError'));
    await expect(readAttachment(new File(['x'], 'a.png'), d)).rejects.toThrow('a.png could not be opened as a picture.');
    expect(d.onStatus).toHaveBeenLastCalledWith(null);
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

describe('deepResearchFits', () => {
  // Deep Research sends only the typed question, so a follow-up such as "redo the
  // comparison" lost the conversation and its documents and searched the word instead.
  const composed = composeMessage('compare these', [
    { name: 'v1.docx', text: 'one', kind: 'document' },
  ]);

  it('takes a first question with nothing attached', () => {
    expect(deepResearchFits('what changed in Belgian VAT?', 0)).toBe(true);
  });

  it('leaves a follow-up to the chat, which sees the conversation', () => {
    expect(deepResearchFits('redo the comparison in French', 2)).toBe(false);
  });

  it('leaves a message with documents to the chat, which reads them', () => {
    expect(composed).toContain('--- v1.docx');
    expect(deepResearchFits(composed, 0)).toBe(false);
  });
});
