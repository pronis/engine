// Must stay the first import: fills in crypto.randomUUID before any module uses it.
import './lib/polyfills';
import './lib/url-token';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { registerSW } from 'virtual:pwa-register';
import { ErrorBoundary } from './components/ErrorBoundary';
import App from './App';
import { phoneBuild } from './lib/guest';
import { initApiBase } from './lib/api';
import { initAnalytics } from './lib/analytics';
import { installSessionGuard } from './lib/session-expiry';
import './index.css';

function applyTheme() {
  try {
    const raw = localStorage.getItem('openjarvis-settings');
    const settings = raw ? JSON.parse(raw) : {};
    const theme = settings.theme || 'system';
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
      document.documentElement.classList.remove('light');
    } else if (theme === 'light') {
      document.documentElement.classList.add('light');
      document.documentElement.classList.remove('dark');
    }
  } catch { /* use system default */ }
}

applyTheme();
installSessionGuard();
// The service worker serves the previous build's files first; in autoUpdate mode
// this reloads the page once the new worker takes over, so a rebuild shows without
// a manual refresh. A no-op where the plugin is disabled (Tauri).
registerSW({ immediate: true });
// The phone build scales rem-based text and spacing and widens tap targets (index.css, `.phone`).
if (phoneBuild()) document.documentElement.classList.add('phone');

// Fetch the API base URL from the Tauri backend before rendering.
// This ensures JARVIS_PORT is defined in one place (the Rust backend).
// In non-Tauri environments this is a no-op.
initApiBase().finally(() => {
  // Kick off analytics init in the background — it's never awaited so
  // a slow/failed identity fetch never delays UI render.
  void initAnalytics();

  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <ErrorBoundary>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </ErrorBoundary>
    </StrictMode>,
  );
});
