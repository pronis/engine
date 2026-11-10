import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('./SpeakMessageButton', () => ({ SpeakMessageButton: () => null }));
vi.mock('./XRayFooter', () => ({ XRayFooter: () => null }));
vi.mock('../../lib/store', () => ({ useAppStore: () => undefined }));

import { MessageBubble } from './MessageBubble';
import type { ChatMessage } from '../../types';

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
