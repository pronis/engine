import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({
  conversations: [{ id: 'c1', title: 'A talk', updatedAt: Date.now(), messages: [] }],
  activeId: null,
  streamState: { isStreaming: false, conversationId: null },
  selectConversation: () => {},
  deleteConversation: vi.fn(),
}));
vi.mock('../lib/store', () => ({
  useAppStore: (select: (s: typeof state) => unknown) => select(state),
}));

import { pressArmed } from './ArmedDelete';
import { ConversationList } from './Sidebar/ConversationList';

describe('two-press delete', () => {
  it('one press arms and deletes nothing; a second press deletes', () => {
    const first = pressArmed(false);
    expect(first).toEqual({ armed: true, fire: false });
    expect(pressArmed(first.armed)).toEqual({ armed: false, fire: true });
  });

  it('the sidebar bin is the two-press one, not a one-press delete', () => {
    const html = renderToStaticMarkup(<MemoryRouter><ConversationList searchQuery="" /></MemoryRouter>);
    expect(html.match(/data-armed-delete/g)).toHaveLength(1);
    expect(html).toContain('aria-label="Delete conversation"');
    expect(state.deleteConversation).not.toHaveBeenCalled();
  });
});
