import { renderToStaticMarkup } from 'react-dom/server';
import { StaticRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

// The store's server snapshot ignores later updates, so the sidebar reads a plain object here.
const state = vi.hoisted(() => ({
  settings: { theme: 'system', showAdvancedPages: false },
  messages: [], sidebarOpen: true, selectedModel: '', serverInfo: null, modelLoading: false, deepResearch: false,
  toggleSidebar: () => {}, createConversation: () => {}, setCommandPaletteOpen: () => {}, updateSettings: () => {},
}));
const owner = vi.hoisted(() => ({ yes: false }));
vi.mock('../../lib/store', () => ({ useAppStore: (select: (s: typeof state) => unknown) => select(state) }));
vi.mock('./ConversationList', () => ({ ConversationList: () => null }));
vi.mock('../../lib/ownerGate', () => ({ useOwner: () => owner.yes }));

import { Sidebar } from './Sidebar';

const render = () => renderToStaticMarkup(<StaticRouter location="/"><Sidebar /></StaticRouter>);

describe('the owner pages in the sidebar', () => {
  it('lists Talk and Events and news for the owner only', () => {
    owner.yes = true;
    expect(render()).toContain('Talk');
    expect(render()).toContain('Events and news');
    owner.yes = false;
    expect(render()).not.toContain('Events and news');
    expect(render()).not.toContain('>Talk<');
  });
});
