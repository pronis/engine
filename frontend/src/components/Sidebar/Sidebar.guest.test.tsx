import { renderToStaticMarkup } from 'react-dom/server';
import { StaticRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

// The store's server snapshot ignores later updates, so the sidebar reads a plain object here.
const state = vi.hoisted(() => ({
  settings: { theme: 'system', showAdvancedPages: false },
  messages: [],
  sidebarOpen: true,
  selectedModel: '',
  serverInfo: null,
  modelLoading: false,
  deepResearch: false,
  toggleSidebar: () => {},
  createConversation: () => {},
  setCommandPaletteOpen: () => {},
  updateSettings: () => {},
}));
vi.mock('../../lib/store', () => ({
  useAppStore: (select: (s: typeof state) => unknown) => select(state),
}));
vi.mock('./ConversationList', () => ({ ConversationList: () => null }));

import { setGuestMode } from '../../lib/guest';
import { Sidebar } from './Sidebar';

const labels = ['Agents', 'Cockpit'];
const render = () => renderToStaticMarkup(<StaticRouter location="/"><Sidebar /></StaticRouter>);

afterEach(() => {
  setGuestMode(false);
  state.settings.showAdvancedPages = false;
});

describe('Sidebar in guest mode', () => {
  it('hides Agents and Cockpit by default and keeps the rest, with the guide as "Guide"', () => {
    setGuestMode(true);
    const html = render();
    for (const l of labels) expect(html).not.toContain(l);
    for (const l of ['Chat', 'Data Sources', 'Settings', 'Guide']) expect(html).toContain(l);
    expect(html).not.toContain('Get Started');
  });

  it('shows them once the switch is on', () => {
    setGuestMode(true);
    state.settings.showAdvancedPages = true;
    const html = render();
    for (const l of labels) expect(html).toContain(l);
  });

  it('shows them outside guest mode, with the original Get Started', () => {
    for (const l of labels) expect(render()).toContain(l);
    expect(render()).toContain('Get Started');
  });
});
