import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => ({
  checkHealth: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  fetchSavings: vi.fn(),
  fetchSpeechHealth: vi.fn(),
  fetchErrorAgents: vi.fn(),
}));
vi.mock('./useAgentEvents', () => ({ buildWsUrl: vi.fn(), buildWsProtocols: vi.fn() }));

import {
  GUEST_HIDDEN_PAGES,
  guestNoticeHidden,
  speechControlsShown,
  updaterToggleShown,
  modelPickerTabs,
  updateCheckReady,
  sourceNoticesReady,
  GUEST_HIDDEN_SOURCES,
  getGuestMode,
  hiddenInGuestMode,
  loadGuestMode,
  remoteGuestMode,
  setGuestMode,
  shouldOpenOptIn,
  visiblePages,
  usesGoogleSignIn,
  ownerGuestView,
  GOOGLE_SIGN_IN_SOURCES,
  isNarrow,
  panelStartsOpen,
  sourceHiddenInGuest,
  emptyChatHint,
  googleTestUserNote,
  agentStreamWanted,
  toasterPlacement,
} from './guest';
import { SOURCES } from './sources';
import { reduceNotifications } from './notifications';
import type { SourceStatus } from './sources';

const status = (id: string): SourceStatus => ({
  id,
  label: id,
  state: 'offline',
  since: 1000,
  detail: 'unreachable',
});

afterEach(() => setGuestMode(false));

describe('guest mode', () => {
  it('is unknown until the shell answers, and only a clear true is a guest', async () => {
    expect(getGuestMode()).toBeNull();
    await loadGuestMode(async () => true);
    expect(getGuestMode()).toBe(true);
    await loadGuestMode(async () => 'yes');
    expect(getGuestMode()).toBe(false);
    await loadGuestMode(async () => {
      throw new Error('no such command');
    });
    expect(getGuestMode()).toBe(false);
  });

  it('shows the Share-your-savings pop-up once to a non-guest and never to a guest', () => {
    expect(shouldOpenOptIn(false, false, true)).toBe(true);
    expect(shouldOpenOptIn(false, true, true)).toBe(false);
    expect(shouldOpenOptIn(true, false, true)).toBe(false);
    // Not asked yet: no guess either way.
    expect(shouldOpenOptIn(null, false, true)).toBe(false);
  });

  it('never opens the savings pop-up in a build without the leaderboard key', () => {
    expect(shouldOpenOptIn(false, false, false)).toBe(false);
    expect(shouldOpenOptIn(false, false)).toBe(false);
  });

  it('hides the speech and gateway chips for a guest, and nothing else', () => {
    // The population is real: both hidden ids are sources the app registers.
    expect([...GUEST_HIDDEN_SOURCES]).toEqual(['speech', 'gateway', 'agents-ws']);
    for (const id of GUEST_HIDDEN_SOURCES) expect(SOURCES.map((s) => s.id)).toContain(id);

    const all = SOURCES.map((s) => status(s.id));
    const shown = hiddenInGuestMode(all, true).map((s) => s.id);
    expect(shown).toEqual(SOURCES.map((s) => s.id).filter((id) => !GUEST_HIDDEN_SOURCES.includes(id)));
    expect(shown).toContain('api');
    expect(hiddenInGuestMode(all, false)).toEqual(all);
    expect(hiddenInGuestMode(all, null)).toEqual(all);
  });

  it('raises no offline notice for a hidden source in guest mode', () => {
    const notices = (guest: boolean | null) =>
      reduceNotifications(
        hiddenInGuestMode(
          SOURCES.map((s) => status(s.id)),
          guest,
        ).map((s) => ({ source: 'source' as const, status: s })),
      ).map((n) => n.id);
    expect(notices(false).some((id) => id.startsWith('source:speech'))).toBe(true);
    expect(notices(true).some((id) => id.startsWith('source:speech'))).toBe(false);
    expect(notices(true).some((id) => id.startsWith('source:api'))).toBe(true);
  });
});

describe('notices on a fresh guest install', () => {
  it('waits for guest mode and a backend that has answered once before any source notice', () => {
    expect(sourceNoticesReady(null, true)).toBe(false);
    // the engine still starting: its probes answer offline, which is not an outage
    expect(sourceNoticesReady(true, false)).toBe(false);
    expect(sourceNoticesReady(false, false)).toBe(false);
    expect(sourceNoticesReady(true, true)).toBe(true);
    expect(sourceNoticesReady(false, true)).toBe(true);
  });

  it('lets a guest hear only that the engine is unreachable, until advanced pages are on', () => {
    const run = { source: 'run', event: {} } as never;
    const api = { source: 'source', status: { id: 'api' } } as never;
    expect(guestNoticeHidden(run, true, false)).toBe(true);
    expect(guestNoticeHidden(api, true, false)).toBe(false);
    expect(guestNoticeHidden(run, true, true)).toBe(false);
    expect(guestNoticeHidden(run, false, false)).toBe(false);
    expect(guestNoticeHidden(run, null, false)).toBe(false);
  });
});

describe('settings controls a guest install cannot use', () => {
  it('shows the speech rows to a guest only once the TTS backend answers available', () => {
    expect(speechControlsShown(true, null)).toBe(false);
    expect(speechControlsShown(true, false)).toBe(false);
    expect(speechControlsShown(true, true)).toBe(true);
    for (const g of [false, null]) for (const a of [null, false, true]) expect(speechControlsShown(g, a)).toBe(true);
  });
});

describe('auto-update in a guest build', () => {
  it('hides the toggle for a guest only', () => {
    expect(updaterToggleShown(true)).toBe(false);
    expect(updaterToggleShown(false)).toBe(true);
    expect(updaterToggleShown(null)).toBe(true);
  });

  it('checks for updates in a guest build too, once guest mode is known', () => {
    expect(updateCheckReady(true)).toBe(true);
    expect(updateCheckReady(false)).toBe(true);
    expect(updateCheckReady(null)).toBe(false);
  });
});

describe('sidebar pages in guest mode', () => {
  const pages = ['/', '/agents', '/data-sources', '/cockpit', '/settings', '/get-started'].map((path) => ({ path }));
  const paths = (g: boolean | null, advanced: boolean) => visiblePages(pages, g, advanced).map((p) => p.path);

  it('hides Agents and Cockpit for a guest until the switch is on, and keeps the guide', () => {
    expect([...GUEST_HIDDEN_PAGES]).toEqual(['/agents', '/cockpit']);
    expect(paths(true, false)).toEqual(['/', '/data-sources', '/settings', '/get-started']);
    expect(paths(true, true)).toEqual(pages.map((p) => p.path));
  });

  it('hides nothing outside guest mode, or while it is not known yet', () => {
    expect(paths(false, false)).toEqual(pages.map((p) => p.path));
    expect(paths(null, false)).toEqual(pages.map((p) => p.path));
  });

  it("drops Data Sources on a guest's phone, whatever the switch says: its door refuses every connect", () => {
    vi.stubEnv('VITE_REMOTE_AGENT', '1');
    try {
      expect(paths(true, true)).toEqual(['/', '/agents', '/cockpit', '/settings', '/get-started']);
      // the owner's own phone app: the door lets the owner's writes through
      expect(paths(false, false)).toEqual(pages.map((p) => p.path));
    } finally {
      vi.unstubAllEnvs();
    }
  });
});

describe('Google cards in guest mode', () => {
  it('are one sign-in for a guest and the original steps for everyone else', () => {
    expect(GOOGLE_SIGN_IN_SOURCES.length).toBeGreaterThan(0);
    for (const id of GOOGLE_SIGN_IN_SOURCES) {
      expect(usesGoogleSignIn(id, true)).toBe(true);
      expect(usesGoogleSignIn(id, false)).toBe(false);
      expect(usesGoogleSignIn(id, null)).toBe(false);
    }
    expect(usesGoogleSignIn('obsidian', true)).toBe(false);
  });

  it('is one sign-in in any build once the engine carries a Google client', () => {
    for (const id of GOOGLE_SIGN_IN_SOURCES) {
      expect(usesGoogleSignIn(id, false, {}, true)).toBe(true);
      expect(usesGoogleSignIn(id, null, { VITE_GUEST_MODE: '1' }, true)).toBe(true);
      expect(usesGoogleSignIn(id, false, {}, false)).toBe(false);
    }
    expect(usesGoogleSignIn('obsidian', false, {}, true)).toBe(false);
  });
});

describe('the phone app', () => {
  it('is the simplified staff app unless built as the full one, and the web build is a guest only when asked', () => {
    expect(remoteGuestMode({ VITE_REMOTE_AGENT: '1' })).toBe(true);
    expect(remoteGuestMode({ VITE_REMOTE_AGENT: '1', VITE_GUEST_MODE: '' })).toBe(true);
    expect(remoteGuestMode({ VITE_REMOTE_AGENT: '1', VITE_GUEST_MODE: '0' })).toBe(false);
    expect(remoteGuestMode({})).toBe(false);
    expect(remoteGuestMode({ VITE_GUEST_MODE: '0' })).toBe(false);
    expect(remoteGuestMode({ VITE_GUEST_MODE: '1' })).toBe(true);
  });

  it('marks only the web build made with VITE_GUEST_MODE=1 as the owner\'s guest view', () => {
    expect(ownerGuestView({ VITE_GUEST_MODE: '1' })).toBe(true);
    expect(ownerGuestView({})).toBe(false);
    expect(ownerGuestView({ VITE_REMOTE_AGENT: '1', VITE_GUEST_MODE: '1' })).toBe(false);
  });

  it('gives a public build no one-tap Google sign-in or test-user note: it embeds no Google app', () => {
    expect(usesGoogleSignIn('gmail', true, { VITE_UPDATES: 'github' })).toBe(false);
    expect(usesGoogleSignIn('gmail', true, { VITE_UPDATES: 'github' }, true)).toBe(true);
    expect(googleTestUserNote(true, { VITE_UPDATES: 'github' })).toBeNull();
  });

  it('keeps the owner\'s own Google setup steps in his guest view: no embedded Google app there', () => {
    expect(usesGoogleSignIn('gmail', true, { VITE_GUEST_MODE: '1' })).toBe(false);
    expect(usesGoogleSignIn('gmail', true, {})).toBe(true);
  });

  it('never opens the savings pop-up in the staff app', () => {
    expect(shouldOpenOptIn(remoteGuestMode({ VITE_REMOTE_AGENT: '1' }), false)).toBe(false);
  });
});

describe('narrow screens and the phone build', () => {
  it('overlays panels below 768 and keeps wide layouts as they were', () => {
    expect(isNarrow(412)).toBe(true);
    expect(isNarrow(767)).toBe(true);
    expect(isNarrow(768)).toBe(false);
    expect(panelStartsOpen(412)).toBe(false);
    expect(panelStartsOpen(412, true)).toBe(false);
    expect(panelStartsOpen(1280)).toBe(true);
    expect(panelStartsOpen(1280, true)).toBe(true);
    expect(panelStartsOpen(1280, false)).toBe(false);
  });

  it('hides the websocket chip and the empty-chat shortcuts for a guest only', () => {
    expect(GUEST_HIDDEN_SOURCES.length).toBeGreaterThan(0);
    for (const id of GUEST_HIDDEN_SOURCES) {
      expect(sourceHiddenInGuest(id, true)).toBe(true);
      expect(sourceHiddenInGuest(id, false)).toBe(false);
      expect(sourceHiddenInGuest(id, null)).toBe(false);
    }
    expect(sourceHiddenInGuest('api', true)).toBe(false);
    expect(emptyChatHint(true)).toBe('Ask anything.');
    expect(emptyChatHint(false)).toContain('locally');
    expect(agentStreamWanted(true)).toBe(false);
    expect(agentStreamWanted(false)).toBe(true);
  });
});

describe('toasterPlacement', () => {
  it('puts the phone toasts under the 48 px top bar, the desktop ones bottom right', () => {
    expect(toasterPlacement(true)).toEqual({ position: 'top-center', offset: { top: 56 }, mobileOffset: { top: 56 } });
    expect(toasterPlacement(false)).toEqual({ position: 'bottom-right' });
  });

  it("tells a friend to ask for their Google address to be added, never the owner's own page", () => {
    expect(googleTestUserNote(true, { VITE_GUEST_MODE: '1' })).toBeNull();
    expect(googleTestUserNote(false, {})).toBeNull();
    expect(googleTestUserNote(null, {})).toBeNull();
    expect(googleTestUserNote(true, {})).toMatch(/Send them your Google address first/);
  });
});

describe('model picker tabs', () => {
  it('shows a guest on the website or phone only the host\'s models: nothing there downloads or takes a key', () => {
    expect(modelPickerTabs(true, false)).toEqual(['installed']);
  });

  it('keeps downloads and cloud keys for the desktop app, which runs its own engine, and for the owner', () => {
    expect(modelPickerTabs(true, true)).toEqual(['installed', 'catalogue', 'cloud']);
    expect(modelPickerTabs(false, false)).toEqual(['installed', 'catalogue', 'cloud']);
    expect(modelPickerTabs(null, false)).toEqual(['installed', 'catalogue', 'cloud']);
  });
});
