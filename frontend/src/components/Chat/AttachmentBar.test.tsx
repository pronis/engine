import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AttachmentChip, AttachStatus, PasteHint } from './AttachmentBar';

describe('AttachmentBar', () => {
  it('the chip names the file and offers a remove button', () => {
    const html = renderToStaticMarkup(
      <AttachmentChip attachment={{ name: 'minutes.pdf', kind: 'document', text: 't' }} onRemove={() => {}} />,
    );
    expect(html).toContain('data-attachment-chip="document"');
    expect(html).toContain('minutes.pdf');
    expect(html).toContain('aria-label="Remove minutes.pdf"');
  });

  it('a recording chip is marked as one', () => {
    const html = renderToStaticMarkup(
      <AttachmentChip attachment={{ name: 'a.mp3', kind: 'recording', text: 't' }} onRemove={() => {}} />,
    );
    expect(html).toContain('data-attachment-chip="recording"');
  });

  it('the status line mounts nothing when idle, the text when set', () => {
    expect(renderToStaticMarkup(<AttachStatus status={null} />)).toBe('');
    const html = renderToStaticMarkup(<AttachStatus status="Transcribing the recording…" />);
    expect(html).toContain('data-attach-status');
    expect(html).toContain('Transcribing the recording…');
  });

  it('the paste hint says section by section and points to attaching, only when shown', () => {
    expect(renderToStaticMarkup(<PasteHint show={false} />)).toBe('');
    const html = renderToStaticMarkup(<PasteHint show />);
    expect(html).toContain('data-paste-hint');
    expect(html).toContain('section by section');
    expect(html).toContain('few minutes');
    expect(html).toContain('Attaching the file');
  });
});
