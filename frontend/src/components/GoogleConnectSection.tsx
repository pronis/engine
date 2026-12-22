import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { getConnector, startServerOAuth } from '../lib/connectors-api';

// One Google sign-in connects Gmail, Drive, Calendar and Contacts: the engine keeps one Google
// account for all of them, so Calendar stands in for the set.
const GOOGLE = 'gcalendar';

export interface GoogleConnectState {
  /** The engine offers Google: its connector exists and has the site's client. */
  available: boolean;
  connected: boolean;
  busy: boolean;
  error: string;
}

export function GoogleConnectView({ state, onConnect }: { state: GoogleConnectState; onConnect: () => void }) {
  if (!state.available) return null;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
        {state.connected
          ? 'Google is connected: the assistant can read your Gmail, Drive, Calendar and Contacts, draft mail and add events.'
          : 'Connect your Google account so the assistant can read your Gmail, Drive, Calendar and Contacts, draft mail and add events. Google asks you to agree once.'}
      </p>
      {!state.connected && (
        <button
          type="button"
          onClick={onConnect}
          disabled={state.busy}
          className="self-start rounded-lg px-4 py-2 text-sm font-medium"
          style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', opacity: state.busy ? 0.6 : 1 }}
        >
          {state.busy ? 'Waiting for Google…' : 'Connect Google'}
        </button>
      )}
      {state.error && (
        <p role="alert" className="text-sm" style={{ color: 'var(--color-error)' }}>{state.error}</p>
      )}
    </div>
  );
}

/** Settings' Google row on the website: the door adds the signed-in address as Google's hint, so
 * Google opens on that account. `frame` holds it; nothing at all shows when the site has no
 * Google client. */
export function GoogleConnectSection({ frame }: { frame: (body: ReactNode) => ReactNode }) {
  const [state, setState] = useState<GoogleConnectState>({ available: false, connected: false, busy: false, error: '' });

  useEffect(() => {
    getConnector(GOOGLE)
      .then((info) => setState((s) => ({ ...s, available: info.oauth_setup?.has_credentials === true, connected: info.connected })))
      .catch(() => setState((s) => ({ ...s, available: false })));
  }, []);

  const connect = useCallback(async () => {
    setState((s) => ({ ...s, busy: true, error: '' }));
    try {
      await startServerOAuth(GOOGLE);
      setState((s) => ({ ...s, busy: false, connected: true }));
    } catch (e) {
      setState((s) => ({ ...s, busy: false, error: e instanceof Error ? e.message : String(e) }));
    }
  }, []);

  if (!state.available) return null;
  return <>{frame(<GoogleConnectView state={state} onConnect={() => { void connect(); }} />)}</>;
}
