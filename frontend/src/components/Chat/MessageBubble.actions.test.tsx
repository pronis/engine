import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('./SpeakMessageButton', () => ({ SpeakMessageButton: () => null }));
vi.mock('./XRayFooter', () => ({ XRayFooter: () => null }));
vi.mock('../../lib/store', () => ({ useAppStore: () => undefined }));

import { MessageBubble } from './MessageBubble';
import type { ChatMessage } from '../../types';
import { composeMessage } from '../../lib/attachments';

const answer: ChatMessage = { id: 'a', role: 'assistant', content: 'Four.', timestamp: 0 };
const question: ChatMessage = { id: 'q', role: 'user', content: '2+2?', timestamp: 0 };
const noop = () => {};

describe('regenerate and edit buttons', () => {
  it('an answer offers regenerate beside copy only when given the action and not streaming', () => {
    expect(renderToStaticMarkup(<MessageBubble message={answer} onRegenerate={noop} />)).toContain(
      'title="Regenerate answer"',
    );
    expect(renderToStaticMarkup(<MessageBubble message={answer} />)).not.toContain('Regenerate');
    expect(
      renderToStaticMarkup(<MessageBubble message={answer} isLive onRegenerate={noop} />),
    ).not.toContain('Regenerate');
  });

  it('a question offers edit only when given the action', () => {
    expect(renderToStaticMarkup(<MessageBubble message={question} onEdit={noop} />)).toContain(
      'title="Edit message"',
    );
    expect(renderToStaticMarkup(<MessageBubble message={question} />)).not.toContain('Edit message');
  });
});

describe('copy controls', () => {
  const withCode: ChatMessage = { ...answer, content: 'Run:\n\n```sh\nls\n```' };

  it('are absent while the message streams and present once it finishes', () => {
    const live = renderToStaticMarkup(<MessageBubble message={withCode} isLive />);
    expect(live).not.toContain('title="Copy message"');
    expect(live).not.toContain('Copy</button>');
    expect(live).toContain('code-block-wrapper');
    const done = renderToStaticMarkup(<MessageBubble message={withCode} />);
    expect(done).toContain('title="Copy message"');
    expect(done).toContain('Copy</button>');
  });
});

describe('report button', () => {
  const conversation = { id: 'c', title: 't', createdAt: 0, updatedAt: 0, messages: [question, answer] } as any;
  const guest = (door: string | null) => ({ door, conversation, owner: 'Sam', lang: 'en' as const });
  const label = 'title="Report a problem with this answer"';

  it('shows beside copy in a guest build on a finished answer', () => {
    expect(renderToStaticMarkup(<MessageBubble message={answer} report={guest('http://door')} />)).toContain(label);
  });

  it('is absent without a door, without the prop, while streaming, on a question and on a queued answer', () => {
    expect(renderToStaticMarkup(<MessageBubble message={answer} report={guest(null)} />)).not.toContain('Report a problem');
    expect(renderToStaticMarkup(<MessageBubble message={answer} />)).not.toContain('Report a problem');
    expect(renderToStaticMarkup(<MessageBubble message={answer} isLive report={guest('http://door')} />)).not.toContain('Report a problem');
    expect(renderToStaticMarkup(<MessageBubble message={question} report={guest('http://door')} />)).not.toContain('Report a problem');
    expect(renderToStaticMarkup(<MessageBubble message={{ ...answer, queued: true }} report={guest('http://door')} />)).not.toContain('Report a problem');
  });
});

describe('a sent question with attached documents', () => {
  const sent = composeMessage('Compare them', [
    { name: 'report.pdf', kind: 'document', text: 'SECRET-BODY-ONE' },
    { name: 'v2.docx', kind: 'document', text: 'SECRET-BODY-TWO' },
  ]);

  it('shows the typed text and one chip per file, never the document text', () => {
    const html = renderToStaticMarkup(
      <MessageBubble message={{ ...question, content: sent }} onEdit={noop} />,
    );
    expect(html).toContain('Compare them');
    expect(html.match(/data-attachment-chip/g)).toHaveLength(2);
    expect(html).toContain('report.pdf');
    expect(html).toContain('v2.docx');
    expect(html).not.toContain('SECRET-BODY');
    expect(html).not.toContain('Remove');
  });

  it('prefers the names stored on the message', () => {
    const html = renderToStaticMarkup(
      <MessageBubble message={{ ...question, content: sent, attachmentNames: ['only.pdf'] }} />,
    );
    expect(html).toContain('only.pdf');
    expect(html).not.toContain('report.pdf');
  });

  it('a message without attachments renders as before', () => {
    const html = renderToStaticMarkup(<MessageBubble message={question} />);
    expect(html).toContain('2+2?');
    expect(html).not.toContain('data-attachment-chip');
  });
});

describe('the edit button', () => {
  it('sits left of the bubble, visible at rest', () => {
    const html = renderToStaticMarkup(<MessageBubble message={question} onEdit={noop} />);
    expect(html.indexOf('Edit message')).toBeGreaterThan(-1);
    expect(html.indexOf('Edit message')).toBeLessThan(html.indexOf('2+2?'));
    expect(html).not.toContain('opacity-0');
    expect(html).toContain('opacity-50');
  });
});

describe('an interrupted answer', () => {
  const stopped: ChatMessage = { ...answer, content: '', interrupted: true };
  it('says it stopped and offers Run again through the regenerate action', () => {
    const html = renderToStaticMarkup(<MessageBubble message={stopped} onRegenerate={noop} />);
    expect(html).toContain('Stopped when the app closed.');
    expect(html).toContain('>Run again<');
  });
  it('shows the line but no button while the chat cannot run it', () => {
    const html = renderToStaticMarkup(<MessageBubble message={stopped} />);
    expect(html).toContain('Stopped when the app closed.');
    expect(html).not.toContain('Run again');
  });
  it('a normal answer shows neither', () => {
    expect(renderToStaticMarkup(<MessageBubble message={answer} onRegenerate={noop} />)).not.toContain('Run again');
  });
});
