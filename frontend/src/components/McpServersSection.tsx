import { useCallback, useEffect, useReducer } from 'react';
import {
  addMcpServer,
  discoverMcpTools,
  fetchMcpServers,
  removeMcpServer,
  type McpServerSummary,
  type McpToolInfo,
} from '../lib/api';

export interface McpState {
  servers: McpServerSummary[];
  name: string;
  url: string;
  token: string;
  /** Tools found by "Check"; null until a check has run. */
  tools: McpToolInfo[] | null;
  ticked: string[];
  busy: boolean;
  error: string | null;
  notice: string | null;
  confirmRemove: string | null;
}

export const initialMcpState: McpState = {
  servers: [], name: '', url: '', token: '', tools: null, ticked: [],
  busy: false, error: null, notice: null, confirmRemove: null,
};

export type McpAction =
  | { type: 'servers'; servers: McpServerSummary[] }
  | { type: 'field'; field: 'name' | 'url' | 'token'; value: string }
  | { type: 'busy' }
  | { type: 'checked'; tools: McpToolInfo[] }
  | { type: 'toggle'; tool: string }
  | { type: 'saved'; notice: string }
  | { type: 'removed' }
  | { type: 'confirm'; name: string | null }
  | { type: 'error'; message: string };

export function mcpReducer(state: McpState, action: McpAction): McpState {
  switch (action.type) {
    case 'servers':
      return { ...state, servers: action.servers };
    case 'field':
      // Changing the address or key makes the earlier check stale.
      return {
        ...state, [action.field]: action.value, error: null,
        ...(action.field === 'name' ? {} : { tools: null, ticked: [] }),
      };
    case 'busy':
      return { ...state, busy: true, error: null, notice: null };
    case 'checked':
      // Nothing is ticked: the person chooses what the assistant may use.
      return { ...state, busy: false, tools: action.tools, ticked: [] };
    case 'toggle':
      return {
        ...state,
        ticked: state.ticked.includes(action.tool)
          ? state.ticked.filter((t) => t !== action.tool)
          : [...state.ticked, action.tool],
      };
    case 'saved':
      return { ...initialMcpState, servers: state.servers, notice: action.notice };
    case 'removed':
      return { ...state, busy: false, confirmRemove: null, notice: 'Service removed.' };
    case 'confirm':
      return { ...state, confirmRemove: action.name };
    case 'error':
      return { ...state, busy: false, error: action.message };
  }
}

/** A short name for the settings file, from the address ("mail.example.com" -> "mail-example-com"). */
export function suggestName(url: string): string {
  try {
    return new URL(url).hostname.replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40);
  } catch {
    return '';
  }
}

const card = { background: 'var(--color-bg)', border: '1px solid var(--color-border)' };
const input = 'w-full rounded-md px-3 py-2 text-sm';
const button = 'rounded-md px-3 py-1.5 text-sm cursor-pointer disabled:opacity-50';

export function McpServersView({ state, dispatch, onCheck, onSave, onRemove }: {
  state: McpState;
  dispatch: (a: McpAction) => void;
  onCheck: () => void;
  onSave: () => void;
  onRemove: (name: string) => void;
}) {
  const { servers, tools, ticked, busy } = state;
  return (
    <div className="space-y-4">
      <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
        Connect an online service, such as your mailbox, so the assistant can use it. You choose
        exactly what it is allowed to do.
      </p>

      {servers.length === 0 && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>No services connected yet.</p>
      )}
      {servers.map((s) => (
        <div key={s.name} className="rounded-lg p-3 flex items-start justify-between gap-3" style={card}>
          <div className="min-w-0">
            <div className="text-sm font-medium" style={{ color: 'var(--color-text)' }}>{s.name}</div>
            <div className="text-xs break-all" style={{ color: 'var(--color-text-tertiary)' }}>{s.url}</div>
            <div className="text-xs mt-1" style={{ color: 'var(--color-text-secondary)' }}>
              Allowed: {s.include_tools.join(', ') || 'nothing'}
              {s.token_set ? ' · access key saved' : ''}
            </div>
          </div>
          {state.confirmRemove === s.name ? (
            <div className="flex gap-2 shrink-0">
              <button className={button} disabled={busy} onClick={() => onRemove(s.name)}
                style={{ background: 'var(--color-error, #dc2626)', color: '#fff' }}>
                Yes, remove
              </button>
              <button className={button} onClick={() => dispatch({ type: 'confirm', name: null })}
                style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
                Keep
              </button>
            </div>
          ) : (
            <button className={`${button} shrink-0`} onClick={() => dispatch({ type: 'confirm', name: s.name })}
              style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
              Remove
            </button>
          )}
        </div>
      ))}

      <div className="rounded-lg p-3 space-y-2" style={card}>
        <div className="text-sm font-medium" style={{ color: 'var(--color-text)' }}>Add a service</div>
        <input className={input} type="url" placeholder="Service address (https://...)" value={state.url}
          onChange={(e) => dispatch({ type: 'field', field: 'url', value: e.target.value })}
          style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
        <input className={input} type="password" autoComplete="off" placeholder="Access key (if the service asks for one)"
          value={state.token}
          onChange={(e) => dispatch({ type: 'field', field: 'token', value: e.target.value })}
          style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
        <button className={button} disabled={busy || !state.url.trim()} onClick={onCheck}
          style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
          {busy && tools === null ? 'Checking...' : 'Check'}
        </button>

        {tools !== null && (
          <div className="space-y-2 pt-2">
            <div className="text-sm" style={{ color: 'var(--color-text)' }}>
              {tools.length === 0 ? 'This service offers nothing to use.' : 'Tick what the assistant may do:'}
            </div>
            {tools.map((t) => (
              <label key={t.name} className="flex items-start gap-2 text-sm cursor-pointer">
                <input type="checkbox" checked={ticked.includes(t.name)}
                  onChange={() => dispatch({ type: 'toggle', tool: t.name })} />
                <span>
                  <span style={{ color: 'var(--color-text)' }}>{t.name}</span>
                  {t.description && (
                    <span className="block text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{t.description}</span>
                  )}
                </span>
              </label>
            ))}
            <input className={input} placeholder="Name (letters and numbers)" value={state.name}
              onChange={(e) => dispatch({ type: 'field', field: 'name', value: e.target.value })}
              style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
            <button className={button} disabled={busy || ticked.length === 0 || !state.name.trim()} onClick={onSave}
              style={{ background: 'var(--color-accent)', color: '#fff' }}>
              {busy ? 'Saving...' : 'Connect'}
            </button>
          </div>
        )}
      </div>

      {state.error && <p role="alert" className="text-sm" style={{ color: 'var(--color-error, #dc2626)' }}>{state.error}</p>}
      {state.notice && <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>{state.notice}</p>}
    </div>
  );
}

export function McpServersSection() {
  const [state, dispatch] = useReducer(mcpReducer, initialMcpState);

  const load = useCallback(async () => {
    try {
      dispatch({ type: 'servers', servers: await fetchMcpServers() });
    } catch (e) {
      dispatch({ type: 'error', message: (e as Error).message });
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const onCheck = async () => {
    dispatch({ type: 'busy' });
    try {
      const tools = await discoverMcpTools(state.url.trim(), state.token || undefined);
      dispatch({ type: 'checked', tools });
      if (!state.name) dispatch({ type: 'field', field: 'name', value: suggestName(state.url) });
    } catch (e) {
      dispatch({ type: 'error', message: (e as Error).message });
    }
  };

  const onSave = async () => {
    dispatch({ type: 'busy' });
    try {
      const r = await addMcpServer({
        name: state.name.trim(), url: state.url.trim(),
        token: state.token || undefined, include_tools: state.ticked,
      });
      await load();
      dispatch({ type: 'saved', notice: r.live
        ? 'Connected. The assistant can use it now.'
        : 'Saved. Restart the app for the assistant to use it.' });
    } catch (e) {
      dispatch({ type: 'error', message: (e as Error).message });
    }
  };

  const onRemove = async (name: string) => {
    dispatch({ type: 'busy' });
    try {
      await removeMcpServer(name);
      await load();
      dispatch({ type: 'removed' });
    } catch (e) {
      dispatch({ type: 'error', message: (e as Error).message });
    }
  };

  return <McpServersView state={state} dispatch={dispatch} onCheck={onCheck} onSave={onSave} onRemove={onRemove} />;
}
