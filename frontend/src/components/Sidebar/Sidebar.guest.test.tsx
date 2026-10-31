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

const labels = ['Agents', 'Cockpit', 'Get Started'];
const render = () => renderToStaticMarkup(<StaticRouter location="/"><Sidebar /></StaticRouter>);

afterEach(() => {
  setGuestMode(false);
  state.settings.showAdvancedPages = false;
});

describe('Sidebar in guest mode', () => {
  it('hides Agents, Cockpit and Get Started by default and keeps the rest', () => {
    setGuestMode(true);
    const html = render();
    for (const l of labels) expect(html).not.toContain(l);
    for (const l of ['Chat', 'Data Sources', 'Settings']) expect(html).toContain(l);
  });

  it('shows them once the switch is on', () => {
    setGuestMode(true);
    state.settings.showAdvancedPages = true;
    const html = render();
    for (const l of labels) expect(html).toContain(l);
  });

  it('shows them outside guest mode', () => {
    for (const l of labels) expect(render()).toContain(l);
  });
});
