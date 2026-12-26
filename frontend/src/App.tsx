import { lazy, Suspense, useEffect, useState, useCallback, useRef } from 'react';
import { Routes, Route, Navigate, useNavigate } from 'react-router';
import { Layout } from './components/Layout';
import { ChatPage } from './pages/ChatPage';
import { CockpitPage } from './pages/CockpitPage';
import { SettingsPage } from './pages/SettingsPage';
import { GetStartedPage } from './pages/GetStartedPage';
import { AgentsPage } from './pages/AgentsPage';
import { DataSourcesPage } from './pages/DataSourcesPage';
import { CommandPalette } from './components/CommandPalette';
import { SetupScreen } from './components/SetupScreen';
import { toast } from 'sonner';
import { Toaster } from './components/ui/sonner';
import { useAppStore } from './lib/store';
import { fetchModelListing, fetchServerInfo, fetchSavings, submitSavings, isTauri } from './lib/api';
import { OptInModal } from './components/OptInModal';
import { LEADERBOARD_ENABLED } from './lib/supabase';
import { loadGuestMode, phoneBuild, remoteGuestMode, setGuestMode, toasterPlacement, useGuestMode } from './lib/guest';
import { DoorSetup } from './components/DoorForm';
import { SIGNED_OUT, SIGNED_OUT_EVENT, engineUrl, savedDoor } from './lib/door';
import { resumeLinkFromLaunch } from './lib/doorLink';
import { UpdateChecker } from './components/Desktop/UpdateChecker';
import { QuitGuard } from './components/Desktop/QuitGuard';
import { track, hashId } from './lib/analytics';
import { useNotificationInputs } from './lib/notifications';
import { loadWhenOk, registry } from './lib/sources';
import { offerAnalyticsChoice } from './lib/analytics-invitation';
import { leavesTalk, startPath } from './lib/start-route';
import { followOwner, useOwner, useOwnerBase, watchOwner, yesWasFirstAnswer } from './lib/ownerGate';

// The Talk code ships in every build but loads only for the box's owner (the route below is mounted only then).
const TalkPage = lazy(() => import('./pages/TalkPage'));

export default function App() {
  // The owner's Talk socket opens once the door says this person owns the box (or at once in the
  // owner's own build), so the approvals bell and its notification work from every page.
  const owner = useOwner();
  const ownerBase = useOwnerBase();
  useEffect(() => {
    void followOwner(owner);
    // The approvals list comes from another place for an owner, so it is read again.
    registry.refresh('approvals');
  }, [owner, ownerBase]);
  const navigate = useNavigate();
  const wasOwner = useRef(owner);
  useEffect(() => {
    // The Talk route goes with the owner view: leave it rather than show a blank page.
    if (leavesTalk(wasOwner.current, owner, window.location.pathname)) navigate('/', { replace: true });
    wasOwner.current = owner;
  }, [owner, navigate]);
  const opened = useRef(false);
  useEffect(() => {
    if (!owner) return;
    // Once per run: a later `/` reached from the sidebar's Chat would bounce back to Talk.
    if (!opened.current) {
      opened.current = true;
      const to = startPath(yesWasFirstAnswer(), window.location.pathname);
      if (to) navigate(to, { replace: true });
    }
    // An "Answer ready" notification tapped while the app runs (MainActivity.onNewIntent).
    const open = (e: Event) => { if ((e as CustomEvent).detail === '/talk') navigate('/talk'); };
    window.addEventListener('pronis-open', open);
    return () => window.removeEventListener('pronis-open', open);
  }, [owner, navigate]);
  // A public phone build has no door until the person enters one; nothing may call the engine before.
  const [door, setDoor] = useState(engineUrl);
  // The friend's website revoked this phone's sign-in (a 401 signed_out cleared the token): ask for it again.
  const [signedOut, setSignedOut] = useState(false);
  useEffect(() => {
    const hear = () => setSignedOut(true);
    window.addEventListener(SIGNED_OUT_EVENT, hear);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, hear);
  }, []);
  const [setupDone, setSetupDone] = useState(!isTauri() && (!phoneBuild() || !!engineUrl()));
  // The phone killed the app while the person signed in in the browser: the return link started it, so finish from it.
  const [linkNotice, setLinkNotice] = useState('');
  useEffect(() => {
    if (!phoneBuild()) return;
    void resumeLinkFromLaunch().then((back) => {
      if (!back) return;
      if ('error' in back) { setLinkNotice(back.error); return; }
      setSignedOut(false); setDoor(engineUrl()); setSetupDone(true);
    });
  }, []);
  // Asked once the app is connected (setup done), and again when the network or the app comes back.
  useEffect(() => (setupDone ? watchOwner() : undefined), [setupDone]);
  const handleSetupReady = useCallback(() => {
    setSetupDone(true);
    // Only fire once per install — guard against setup screen re-appearing
    // on reinstalls or dev reloads.
    if (!localStorage.getItem('oj-setup-completed')) {
      localStorage.setItem('oj-setup-completed', '1');
      track('setup_completed', { preset: 'default' });
    }
  }, []);
  const prevModelRef = useRef<string>('');
  const setModels = useAppStore((s) => s.setModels);
  const setMedia = useAppStore((s) => s.setMedia);
  const setModelsLoading = useAppStore((s) => s.setModelsLoading);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const setServerInfo = useAppStore((s) => s.setServerInfo);
  const setSavings = useAppStore((s) => s.setSavings);
  const settings = useAppStore((s) => s.settings);
  const commandPaletteOpen = useAppStore((s) => s.commandPaletteOpen);
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const optInEnabled = useAppStore((s) => s.optInEnabled);
  const optInDisplayName = useAppStore((s) => s.optInDisplayName);
  const optInEmail = useAppStore((s) => s.optInEmail);
  const optInAnonId = useAppStore((s) => s.optInAnonId);
  const optInModalSeen = useAppStore((s) => s.optInModalSeen);
  const optInModalOpen = useAppStore((s) => s.optInModalOpen);
  const setOptInModalOpen = useAppStore((s) => s.setOptInModalOpen);
  const markOptInModalSeen = useAppStore((s) => s.markOptInModalSeen);
  const savings = useAppStore((s) => s.savings);
  const guestMode = useGuestMode();

  // Apply theme class to <html>
  useEffect(() => {
    const root = document.documentElement;
    root.classList.remove('dark', 'light');
    if (settings.theme === 'dark') root.classList.add('dark');
    else if (settings.theme === 'light') root.classList.add('light');
  }, [settings.theme]);

  // Sync overlay conversations into the main app
  const importOverlay = useAppStore((s) => s.importOverlayConversation);
  useEffect(() => {
    if (!isTauri()) return;
    importOverlay();
    const interval = setInterval(importOverlay, 5000);
    return () => clearInterval(interval);
  }, [importOverlay]);

  // Wait for desktop setup so a startup request cannot clear the models
  // SetupScreen loaded before handing off to chat.
  useEffect(() => {
    if (!setupDone) return;
    let live = true;
    let stop = () => {};
    setModelsLoading(true);
    fetchModelListing()
      .then((m) => {
        if (live) {
          setModels(m.models);
          setMedia(m.media);
        }
      })
      // Preserve models already loaded by setup if this refresh fails.
      .catch(() => {})
      .finally(() => {
        if (live) setModelsLoading(false);
        // the model's computer was off at launch: list again once the engine reads ok, so waiting messages can go
        if (live && !useAppStore.getState().models.length) {
          stop = loadWhenOk(registry, 'api', async () => {
            const m = await fetchModelListing();
            if (!m.models.length) throw new Error('no model listed yet');
            setModels(m.models);
            setMedia(m.media);
          });
        }
      });
    return () => {
      live = false;
      stop();
    };
  }, [setupDone, setModels, setMedia, setModelsLoading]);

  // Fetch server info
  // Asked once the engine answers: at mount a fresh install's engine is still starting, and the
  // chat footer then names a guessed engine. Waits for desktop setup like the model list.
  useEffect(() => {
    if (!setupDone) return;
    return loadWhenOk(registry, 'api', () => fetchServerInfo().then(setServerInfo));
  }, [setupDone, setServerInfo]);

  // Poll savings and optionally share to Supabase
  useEffect(() => {
    const refresh = () =>
      fetchSavings()
        .then((data) => {
          setSavings(data);
          if (LEADERBOARD_ENABLED && optInEnabled && optInDisplayName && data) {
            const claudeEntry = data.per_provider.find(
              (p) => p.provider === 'claude-fable-5',
            );
            const dollarSavings = claudeEntry ? claudeEntry.total_cost : 0;
            const energySaved = data.per_provider.reduce(
              (sum, p) => sum + (p.energy_wh || 0),
              0,
            );
            const flopsSaved = data.per_provider.reduce(
              (sum, p) => sum + (p.flops || 0),
              0,
            );
            submitSavings({
              anon_id: optInAnonId,
              display_name: optInDisplayName,
              email: optInEmail,
              total_calls: data.total_calls,
              total_tokens: data.total_tokens,
              dollar_savings: dollarSavings,
              energy_wh_saved: energySaved,
              flops_saved: flopsSaved,
              token_counting_version: data.token_counting_version ?? 1,
            });
          }
        })
        .catch(() => {});
    refresh();
    const interval = setInterval(refresh, 30000);
    return () => clearInterval(interval);
  }, [optInEnabled, optInDisplayName, optInEmail, optInAnonId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Is this a guest build? The desktop shell says; the phone app's is set at build time.
  useEffect(() => {
    if (!isTauri()) {
      setGuestMode(remoteGuestMode(import.meta.env));
      return;
    }
    loadGuestMode(async () => (await import('@tauri-apps/api/core')).invoke('get_guest_mode'));
    // Asked again once setup is done: a friend's Pronis chosen at first run turns guest mode on then.
  }, [setupDone]);

  // Wait for desktop setup before fetching identity or marking the dialog seen, and for the
  // shell's answer: a guest build never sees it.
  useEffect(() => offerAnalyticsChoice({
    ready: setupDone && guestMode === false,
    sharingModalSeen: optInModalSeen,
    open: () => setOptInModalOpen(true),
    markSharingModalSeen: markOptInModalSeen,
  }), [setupDone, guestMode, optInModalSeen, setOptInModalOpen, markOptInModalSeen]);

  // Fire model_changed when the user switches models. First mount is
  // not a "change" — only emit when both prev and current are real and
  // differ.
  useEffect(() => {
    const prev = prevModelRef.current;
    const curr = selectedModel || '';
    prevModelRef.current = curr;
    if (!prev || !curr || prev === curr) return;
    void (async () => {
      const [fromHash, toHash] = await Promise.all([
        hashId(prev),
        hashId(curr),
      ]);
      track('model_changed', {
        from_model_hash: fromHash,
        to_model_hash: toHash,
      });
    })();
  }, [selectedModel]);

  // app_opened — one-shot per app launch, fires after analytics has had
  // a chance to initialize. platform + version are super-properties
  // registered in analytics.ts initAnalytics, so no per-call props needed.
  useEffect(() => {
    const t = setTimeout(() => {
      track('app_opened', {});
    }, 500);
    return () => clearTimeout(t);
  }, []);

  const toggleSystemPanel = useAppStore((s) => s.toggleSystemPanel);

  // Notifications: every input feeds the store; the newest unseen one is the
  // single toast on screen, replacing the one before it. Sonner dedupes by id.
  useNotificationInputs(useAppStore((s) => s.pushNotification));
  const notifications = useAppStore((s) => s.notifications);
  const toastedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const fresh = notifications.filter((n) => !n.read && !toastedRef.current.has(n.id));
    fresh.forEach((n) => toastedRef.current.add(n.id));
    const newest = fresh[0];
    if (!newest) return;
    toast.dismiss();
    toast[newest.level](newest.title, { id: newest.id, description: newest.body || undefined });
  }, [notifications]);

  // Global keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setCommandPaletteOpen(!commandPaletteOpen);
      }
      if ((e.metaKey || e.ctrlKey) && e.key === 'i') {
        e.preventDefault();
        toggleSystemPanel();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [commandPaletteOpen, setCommandPaletteOpen, toggleSystemPanel]);


  if (phoneBuild() && (!door || signedOut)) {
    return (
      <DoorSetup
        notice={linkNotice || (signedOut ? SIGNED_OUT : '')}
        initial={signedOut ? savedDoor() : ''}
        onSaved={() => { setSignedOut(false); setDoor(engineUrl()); setSetupDone(true); }}
      />
    );
  }

  if (!setupDone) {
    return <SetupScreen onReady={handleSetupReady} />;
  }

  return (
    <>
      <UpdateChecker />
      <QuitGuard />
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<ChatPage />} />
          <Route path="cockpit" element={<CockpitPage />} />
          {/* Old deep links keep working: the cockpit absorbed both pages. */}
          <Route path="dashboard" element={<Navigate to="/cockpit?tab=overview" replace />} />
          <Route path="logs" element={<Navigate to="/cockpit?tab=activity" replace />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="get-started" element={<GetStartedPage />} />
          <Route path="data-sources" element={<DataSourcesPage />} />
          <Route path="agents" element={<AgentsPage />} />
          {owner && <Route path="talk" element={<Suspense fallback={null}><TalkPage /></Suspense>} />}
        </Route>
      </Routes>
      <Toaster {...toasterPlacement(phoneBuild())} visibleToasts={1} closeButton />
      {commandPaletteOpen && <CommandPalette />}
      {optInModalOpen && guestMode !== true && (
        <OptInModal onClose={() => setOptInModalOpen(false)} />
      )}
    </>
  );
}
