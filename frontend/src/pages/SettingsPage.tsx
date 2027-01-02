import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { doorToken, engineUrl, leaveDoor, savedDoor } from '../lib/door';
import { DoorForm } from '../components/DoorForm';
import {
  Palette,
  Globe,
  Cpu,
  Database,
  Info,
  Check,
  Sun,
  Moon,
  Monitor,
  Download,
  Upload,
  Trash2,
  Mic,
  Key,
  Search,
  Brain,
  RefreshCw,
} from 'lucide-react';
import { startingText, useSource } from '../lib/sources';
import { useAppStore, type ThemeMode } from '../lib/store';
import { QUIET_CHOICES, useWakeStatus, wakeLine } from '../hooks/useWake';
import { phoneBuild, speechControlsShown, updaterToggleShown, useGuestMode, webBuild } from '../lib/guest';
import { savedLang } from '../lib/guestGuide';
import { PhoneAssistantSection } from '../components/PhoneAssistantSection';
import { checkAndroidUpdate, doorOf, installAndroidUpdate, isAndroidApp, type AndroidUpdate } from '../lib/androidUpdate';
import { deviceTimeZone, listTimeZones, resolveTimeZone, utcOffsetLabel } from '../lib/timezone';
import {
  checkHealth,
  fetchSpeechHealth,
  fetchTtsHealth,
  getMemoryStats,
  getInferenceSource,
  setInferenceSource,
  getCloudKeyStatus,
  saveCloudKey,
  fetchToolCredentialStatus,
  saveToolCredentials,
  deleteToolCredential,
  isTauri,
  type InferenceSource,
  type MemoryStats,
} from '../lib/api';
import { McpServersSection } from '../components/McpServersSection';
import { GoogleConnectSection } from '../components/GoogleConnectSection';
import { RememberedFactsSection } from '../components/RememberedFactsSection';
import { isAutoUpdateDisabled, setAutoUpdateDisabled } from '../components/Desktop/UpdateChecker';
import { CUSTOM_LAYER_KEY, SLOTS, layoutStore, mergeLayout, useLayout, validateLayout, type LayoutStore, type SurfaceSlot } from '../lib/surfaces';
import { catalogStore, useA2uiCatalog, validateCatalog, type A2uiCatalog, type CatalogStore } from '../lib/a2ui/catalog';

const CLOUD_KEY_STATUS_CHANGED = 'openjarvis-cloud-key-status-changed';

function OllamaModelList() {
  const [models, setModels] = useState<Array<{ name: string; size: number }>>([]);
  useEffect(() => {
    fetch('http://localhost:11434/api/tags')
      .then(r => r.json())
      .then(data => setModels((data.models || []).map((m: any) => ({ name: m.name, size: m.size }))))
      .catch(() => setModels([]));
  }, []);
  if (models.length === 0) return <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>No models loaded</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {models.map(m => (
        <span key={m.name} className="flex items-center gap-1 px-2 py-0.5 rounded text-[10px]"
          style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text)' }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--color-success)', display: 'inline-block' }} />
          {m.name} ({(m.size / 1e9).toFixed(1)} GB)
        </span>
      ))}
    </div>
  );
}

function ApiKeyInput({
  keyName,
  placeholder,
  toolName,
}: {
  keyName: string;
  placeholder: string;
  toolName?: string;
}) {
  const [value, setValue] = useState('');
  const [saved, setSaved] = useState(false);
  const [hasKey, setHasKey] = useState(false);
  const [error, setError] = useState('');
  const desktopKeyStorage = isTauri();
  const serverToolStorage = !desktopKeyStorage && !!toolName;
  const canManage = desktopKeyStorage || serverToolStorage;

  const refresh = useCallback(async () => {
    if (!canManage) {
      setHasKey(false);
      return;
    }
    try {
      const status = desktopKeyStorage
        ? await getCloudKeyStatus()
        : await fetchToolCredentialStatus(toolName!);
      setHasKey(!!status[keyName]);
    } catch {
      setHasKey(false);
    }
  }, [canManage, desktopKeyStorage, keyName, toolName]);

  useEffect(() => {
    void refresh();
    window.addEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
    return () => window.removeEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
  }, [refresh]);

  const save = async (v: string) => {
    const next = v.trim();
    if (!next) return;
    setError('');
    try {
      if (desktopKeyStorage) {
        await saveCloudKey(keyName, next);
      } else if (toolName) {
        await saveToolCredentials(toolName, { [keyName]: next });
      } else {
        return;
      }
      setValue('');
      setHasKey(true);
      setSaved(true);
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      setTimeout(() => setSaved(false), 2000);
    } catch (e: any) {
      setError(e?.message || 'Failed to save API key');
    }
  };

  const remove = async () => {
    setError('');
    try {
      if (desktopKeyStorage) {
        await saveCloudKey(keyName, '');
      } else if (toolName) {
        await deleteToolCredential(toolName, keyName);
      } else {
        return;
      }
      setValue('');
      setHasKey(false);
      setSaved(true);
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      setTimeout(() => setSaved(false), 2000);
    } catch (e: any) {
      setError(e?.message || 'Failed to remove API key');
    }
  };

  return (
    <div className="flex items-center gap-2">
      <input
        type="password"
        value={value}
        onChange={e => setValue(e.target.value)}
        onBlur={() => { if (value.trim()) void save(value); }}
        placeholder={hasKey ? (desktopKeyStorage ? 'Saved in secure storage' : 'Saved by local server') : placeholder}
        disabled={!canManage}
        className="w-48 px-2 py-1 rounded text-xs"
        style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
      {hasKey && (
        <button
          onClick={() => void remove()}
          className="px-2 py-1 rounded text-[10px] cursor-pointer"
          style={{ color: 'var(--color-error)', border: '1px solid var(--color-error)' }}
        >
          Remove
        </button>
      )}
      {saved && <span className="text-[10px]" style={{ color: 'var(--color-success)' }}>Saved</span>}
      {error && <span className="text-[10px]" style={{ color: 'var(--color-error)' }}>{error}</span>}
    </div>
  );
}

function CloudProviderStatus({ label, keyName }: { label: string; keyName: string }) {
  const [hasKey, setHasKey] = useState(false);
  const desktopKeyStorage = isTauri();

  const refresh = useCallback(async () => {
    if (!desktopKeyStorage) {
      setHasKey(false);
      return;
    }
    try {
      const status = await getCloudKeyStatus();
      setHasKey(!!status[keyName]);
    } catch {
      setHasKey(false);
    }
  }, [desktopKeyStorage, keyName]);

  useEffect(() => {
    void refresh();
    window.addEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
    return () => window.removeEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
  }, [refresh]);

  return (
    <span className="flex items-center gap-1 text-xs" style={{ color: 'var(--color-text-secondary)' }}>
      <span style={{
        width: 6, height: 6, borderRadius: '50%', display: 'inline-block',
        background: hasKey ? 'var(--color-success)' : 'var(--color-text-tertiary)',
      }} />
      {label}
    </span>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div
      className="rounded-xl p-5"
      style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
    >
      <h3 className="text-sm font-semibold mb-4" style={{ color: 'var(--color-text)' }}>
        {title}
      </h3>
      {children}
    </div>
  );
}

/** A label and its control on one line; on a narrow screen the control drops below the label
 * instead of squeezing it to a column one word wide. `wide`: the control takes that whole line. */
function SettingRow({ label, description, wide, children }: { label: string; description?: string; wide?: boolean; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
      <div className="min-w-0 flex-[1_1_9rem]">
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>{label}</div>
        {description && (
          <div className="text-xs mt-0.5 break-words" style={{ color: 'var(--color-text-tertiary)' }}>{description}</div>
        )}
      </div>
      <div className={wide ? 'basis-full sm:basis-auto' : 'max-w-full'}>{children}</div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Settings → Interface: the owner's view of ui.json and the catalog
// ---------------------------------------------------------------------------

export type UiFileKind = 'layout' | 'catalog';

/** A pasted file: accepted, or the first error with the JSON pointer (or line:column) it sits at. */
export type PasteCheck =
  | { ok: true; kind: 'layout'; slots: SurfaceSlot[] }
  | { ok: true; kind: 'catalog'; catalog: A2uiCatalog }
  | { ok: false; path: string; message: string };

// The engine names a byte offset; the owner reads lines.
function syntaxPath(text: string, message: string): string {
  const m = /position (\d+)/.exec(message);
  if (!m) return 'document';
  const before = text.slice(0, Number(m[1]));
  const line = before.split('\n').length;
  const column = before.length - before.lastIndexOf('\n');
  return `line ${line}, column ${column}`;
}

export function checkPaste(kind: UiFileKind, text: string): PasteCheck {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { ok: false, path: syntaxPath(text, message), message };
  }
  if (kind === 'layout') {
    const check = validateLayout(raw);
    return check.ok ? { ok: true, kind, slots: mergeLayout(SLOTS, check.entries) } : { ok: false, path: check.path, message: check.error };
  }
  const check = validateCatalog(raw);
  return check.ok ? { ok: true, kind, catalog: check.catalog } : { ok: false, path: check.path, message: check.error };
}

/** The current layout written back as a ui.json: what the file would say to reproduce it. */
export function layoutAsFile(slots: SurfaceSlot[]): string {
  const present = new Map(slots.map((s) => [s.id, s]));
  const entries = SLOTS.map((base) => {
    const s = present.get(base.id);
    return s ? { id: s.id, title: s.title, tab: s.tab, order: s.order } : { id: base.id, hidden: true };
  });
  return JSON.stringify({ slots: entries }, null, 2);
}

function customLayerPersisted(): boolean {
  try {
    return localStorage.getItem(CUSTOM_LAYER_KEY) !== 'off';
  } catch {
    return true;
  }
}

const monoBox = { background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' };
const smallButton = 'px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-default';

function UiFile({ kind, name, current, sourceLabel, onApply, onReset }: {
  kind: UiFileKind;
  name: string;
  current: string;
  sourceLabel: string;
  onApply: (check: PasteCheck & { ok: true }) => void;
  onReset: () => void;
}) {
  const [text, setText] = useState('');
  const check = text.trim() ? checkPaste(kind, text) : null;
  return (
    <div className="py-3" data-ui-file={kind} style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
      <div className="flex items-center justify-between">
        <div>
          <div className="text-sm" style={{ color: 'var(--color-text)' }}>{name}</div>
          <div className="text-xs mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>{sourceLabel}</div>
        </div>
        <button data-ui-reset={kind} onClick={() => { setText(''); onReset(); }} className={smallButton} style={monoBox}>
          Reset to default
        </button>
      </div>
      <pre data-ui-current={kind} className="mt-2 p-3 rounded-lg text-xs overflow-auto max-h-48" style={monoBox}>{current}</pre>
      <textarea
        data-ui-paste={kind}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={`Paste a replacement ${name} here; it is checked as you type and applied in memory until the next load.`}
        rows={4}
        spellCheck={false}
        className="mt-2 w-full p-3 rounded-lg text-xs font-mono outline-none resize-y"
        style={monoBox}
      />
      <div className="flex items-center justify-between mt-2 gap-3">
        <div data-ui-result={kind} data-ok={check ? String(check.ok) : undefined} className="text-xs min-w-0 truncate" style={{ color: check && !check.ok ? 'var(--color-error)' : 'var(--color-text-tertiary)' }}>
          {check === null ? 'Nothing pasted.' : check.ok ? 'Valid.' : `${check.path} — ${check.message}`}
        </div>
        <button data-ui-apply={kind} disabled={!check?.ok} onClick={() => { if (check?.ok) onApply(check); }} className={smallButton} style={monoBox}>
          Apply
        </button>
      </div>
    </div>
  );
}

/** Shows the two files as the app holds them, checks a paste, applies it live, and drops it on reset. */
export function InterfaceSection({ layout = layoutStore, catalog = catalogStore }: { layout?: LayoutStore; catalog?: CatalogStore }) {
  const layoutNow = useLayout(layout);
  const catalogNow = useA2uiCatalog(catalog);
  const [customOn, setCustomOn] = useState(customLayerPersisted);
  const toggleCustom = () => {
    const next = !customOn;
    try {
      if (next) localStorage.removeItem(CUSTOM_LAYER_KEY);
      else localStorage.setItem(CUSTOM_LAYER_KEY, 'off');
    } catch {
      // storage denied: the switch still reads what the page will do on the next load
    }
    setCustomOn(next);
  };
  const layoutLabel = layoutNow.status ? `file rejected: ${layoutNow.status.detail ?? 'unreadable'} — built-in layout shown` : 'the layout in effect, written as the file';
  const catalogLabel = { pending: 'loading the served file', file: 'the served file', fallback: `file rejected: ${catalogNow.detail ?? 'unreadable'} — built-in vocabulary shown`, pasted: 'a pasted catalog, in memory until the next load' }[catalogNow.source];
  return (
    <Section title="Interface">
      <SettingRow label="Custom layer" description="ui.json, authored pages and the catalog, like ?ui=off when off. Applies on the next load.">
        <button
          data-ui-custom-switch
          data-on={String(customOn)}
          role="switch"
          aria-checked={customOn}
          onClick={toggleCustom}
          className={smallButton}
          style={{ ...monoBox, color: customOn ? 'var(--color-text)' : 'var(--color-text-tertiary)' }}
        >
          {customOn ? 'On' : 'Off'}
        </button>
      </SettingRow>
      <UiFile
        kind="layout"
        name="ui.json"
        current={layoutAsFile(layoutNow.slots)}
        sourceLabel={layoutLabel}
        onApply={(check) => { if (check.kind === 'layout') layout.override({ slots: check.slots, status: null }); }}
        onReset={() => layout.override(null)}
      />
      <UiFile
        kind="catalog"
        name="a2ui-catalog.json"
        current={JSON.stringify(catalogNow.catalog, null, 2)}
        sourceLabel={catalogLabel}
        onApply={(check) => { if (check.kind === 'catalog') catalog.override(check.catalog); }}
        onReset={() => catalog.override(null)}
      />
      <p className="text-xs pt-3" style={{ color: 'var(--color-text-tertiary)' }}>
        The format, the rule keys and the closed vocabulary are described in <a href="/README-ui.md" target="_blank" rel="noopener noreferrer" style={{ color: 'var(--color-accent)' }}>README-ui.md</a>, next to the files.
      </p>
    </Section>
  );
}

type MemoryStatus =
  | { kind: 'loading' }
  | { kind: 'ready'; stats: MemoryStats }
  | { kind: 'error'; message: string };

export function MemoryStatusRow({
  status,
  onRetry,
  starting = false,
}: {
  status: MemoryStatus;
  onRetry: () => void;
  /** the engine has not answered since the app opened: a failed read is loading, not broken */
  starting?: boolean;
}) {
  const stats = status.kind === 'ready' ? status.stats : null;
  const description = status.kind === 'error'
    ? (starting ? startingText() : status.message)
    : status.kind === 'loading'
      ? 'Checking memory backend...'
      : stats?.backend === 'none'
        ? 'Memory is not configured'
        : `${stats?.backend} backend — ${stats?.entries} entries`;
  const label = status.kind === 'loading'
    ? 'Checking...'
    : stats?.backend === 'none'
      ? 'Not configured'
      : stats
        ? `${stats.entries} entries`
        : starting ? startingText() : 'Unavailable';

  return (
    <SettingRow label="Memory status" description={description}>
      <div className="flex items-center gap-2">
        <Brain size={14} style={{ color: stats && stats.backend !== 'none' ? 'var(--color-accent)' : 'var(--color-text-tertiary)' }} />
        <span className="text-xs whitespace-nowrap" style={{ color: 'var(--color-text-secondary)' }}>
          {label}
        </span>
        {status.kind === 'error' && (
          <button
            type="button"
            onClick={onRetry}
            className="text-xs underline cursor-pointer whitespace-nowrap"
            style={{ color: 'var(--color-accent)' }}
          >
            Retry
          </button>
        )}
      </div>
    </SettingRow>
  );
}

const themeOptions: { value: ThemeMode; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'dark', label: 'Dark', icon: Moon },
  { value: 'system', label: 'System', icon: Monitor },
];

export function SettingsPage() {
  const settings = useAppStore((s) => s.settings);
  const timeZones = useMemo(listTimeZones, []);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const guestMode = useGuestMode();
  const wakeStatus = useWakeStatus();
  // The phone's engine is the door's: its source, models, keys, services and layout are the
  // owner's, and the door refuses a guest's writes to them, so those sections stay off the phone.
  const phone = phoneBuild();
  const conversations = useAppStore((s) => s.conversations);
  const serverInfo = useAppStore((s) => s.serverInfo);
  const engineStarting = useSource('api').state === 'starting';
  const [healthy, setHealthy] = useState<boolean | null>(null);
  const [speechBackendAvailable, setSpeechBackendAvailable] = useState<boolean | null>(null);
  const [ttsBackend, setTtsBackend] = useState<{ available: boolean; backend?: string; voice_id?: string } | null>(null);
  const [saved, setSaved] = useState(false);

  const [autoUpdateEnabled, setAutoUpdateEnabled] = useState(() => !isAutoUpdateDisabled());
  const [updateCheckState, setUpdateCheckState] = useState<'idle' | 'checking' | 'available' | 'latest'>('idle');

  const handleAutoUpdateToggle = useCallback((enabled: boolean) => {
    setAutoUpdateEnabled(enabled);
    setAutoUpdateDisabled(!enabled);
  }, []);

  const [apk, setApk] = useState<AndroidUpdate | null>(null);
  // How the phone app's own install goes: downloading, installing, or why it stopped.
  const [apkNote, setApkNote] = useState('');
  const handleCheckNow = useCallback(async () => {
    if (apk) {
      await installAndroidUpdate(apk, (p) => setApkNote(
        p.state === 'downloading' ? 'Downloading…' : p.state === 'installing' ? 'Installing: confirm on the screen Android shows' : p.detail,
      )).catch(() => {});
      return;
    }
    // The phone app is not isTauri() (it runs a remote agent), so its check would never start.
    if (!isTauri() && !isAndroidApp()) return;
    setUpdateCheckState('checking');
    try {
      if (isAndroidApp()) {
        // Tauri's updater is desktop only: the phone reads the door's android.json, as UpdateChecker does.
        const found = await checkAndroidUpdate(
          doorOf(engineUrl()), import.meta.env.VITE_APP_VERSION ?? '');
        setApk(found);
        setUpdateCheckState(found ? 'available' : 'latest');
        if (!found) setTimeout(() => setUpdateCheckState('idle'), 4000);
        return;
      }
      const { check } = await import('@tauri-apps/plugin-updater');
      const update = await check();
      setUpdateCheckState(update ? 'available' : 'latest');
      setTimeout(() => setUpdateCheckState('idle'), 4000);
    } catch {
      setUpdateCheckState('idle');
    }
  }, [apk]);

  const [memoryStatus, setMemoryStatus] = useState<MemoryStatus>({ kind: 'loading' });
  const memoryRequestId = useRef(0);
  const [memoryEnabled, setMemoryEnabled] = useState(() => {
    try { return localStorage.getItem('openjarvis-memory-enabled') !== 'false'; } catch { return true; }
  });
  const [memoryBackend, setMemoryBackend] = useState(() => {
    try { return localStorage.getItem('openjarvis-memory-backend') || 'sqlite'; } catch { return 'sqlite'; }
  });
  const [memoryTopK, setMemoryTopK] = useState(() => {
    try { return parseInt(localStorage.getItem('openjarvis-memory-top-k') || '5'); } catch { return 5; }
  });
  const [memoryMinScore, setMemoryMinScore] = useState(() => {
    try { return parseFloat(localStorage.getItem('openjarvis-memory-min-score') || '0.1'); } catch { return 0.1; }
  });
  const [memoryMaxTokens, setMemoryMaxTokens] = useState(() => {
    try { return parseInt(localStorage.getItem('openjarvis-memory-max-tokens') || '2048'); } catch { return 2048; }
  });

  const [srcKind, setSrcKind] = useState<InferenceSource['kind']>('ollama');
  const [customHost, setCustomHost] = useState('http://localhost:1234/v1');
  const [customModel, setCustomModel] = useState('');
  const [customEngine, setCustomEngine] = useState('lmstudio');
  const [customKey, setCustomKey] = useState('');
  const [srcMsg, setSrcMsg] = useState('');

  useEffect(() => {
    getInferenceSource().then((s) => {
      setSrcKind(s.kind);
      if (s.host) setCustomHost(s.host);
      if (s.model) setCustomModel(s.model);
      if (s.engine) setCustomEngine(s.engine);
    }).catch(() => {});
  }, []);

  const saveSource = useCallback(async () => {
    try {
      if (srcKind === 'custom') {
        await setInferenceSource({ kind: 'custom', host: customHost, model: customModel, engine: customEngine, apiKey: customKey || undefined });
      } else {
        await setInferenceSource({ kind: 'ollama' });
      }
      setSrcMsg('Saved — restart the app to apply.');
    } catch (e: any) {
      setSrcMsg(e?.message ?? 'Failed to save.');
    }
  }, [srcKind, customHost, customModel, customEngine, customKey]);

  const refreshMemoryStatus = useCallback(async () => {
    const requestId = ++memoryRequestId.current;
    setMemoryStatus({ kind: 'loading' });
    try {
      const stats = await getMemoryStats();
      if (requestId === memoryRequestId.current) {
        setMemoryStatus({ kind: 'ready', stats });
      }
    } catch (error) {
      if (requestId === memoryRequestId.current) {
        setMemoryStatus({
          kind: 'error',
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  }, []);

  useEffect(() => {
    void refreshMemoryStatus();
    const onFocus = () => { void refreshMemoryStatus(); };
    window.addEventListener('focus', onFocus);
    return () => {
      window.removeEventListener('focus', onFocus);
      ++memoryRequestId.current;
    };
  }, [refreshMemoryStatus, settings.apiUrl, engineStarting]);

  useEffect(() => {
    checkHealth().then(setHealthy);
    fetchSpeechHealth()
      .then((h) => setSpeechBackendAvailable(h.available))
      .catch(() => setSpeechBackendAvailable(false));
    fetchTtsHealth()
      .then((h) => setTtsBackend(h))
      .catch(() => setTtsBackend({ available: false }));
  }, [engineStarting]);

  const showSaved = () => {
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  const handleExport = () => {
    const data = localStorage.getItem('openjarvis-conversations') || '{}';
    const blob = new Blob([data], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `openjarvis-export-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImport = () => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.json';
    input.onchange = (e) => {
      const file = (e.target as HTMLInputElement).files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        try {
          const data = JSON.parse(ev.target?.result as string);
          if (data.version === 1) {
            localStorage.setItem('openjarvis-conversations', JSON.stringify(data));
            useAppStore.getState().loadConversations();
            showSaved();
          }
        } catch {}
      };
      reader.readAsText(file);
    };
    input.click();
  };

  const [confirmClear, setConfirmClear] = useState(false);
  const handleClear = () => {
    if (!confirmClear) {
      setConfirmClear(true);
      setTimeout(() => setConfirmClear(false), 3000);
      return;
    }
    localStorage.removeItem('openjarvis-conversations');
    useAppStore.getState().loadConversations();
    setConfirmClear(false);
    showSaved();
  };

  return (
    <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6 sm:py-10">
      <div className="max-w-2xl mx-auto">
        <header className="mb-6">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>
              Settings
            </h1>
            {saved && (
              <span className="flex items-center gap-1 text-xs px-2 py-1 rounded-full" style={{
                background: 'var(--color-accent-subtle)',
                color: 'var(--color-success)',
              }}>
                <Check size={12} /> Saved
              </span>
            )}
          </div>
          <p className="text-sm mt-2 max-w-2xl" style={{ color: 'var(--color-text-secondary)' }}>
            App preferences — appearance, model defaults, keyboard shortcuts, and data management.
          </p>
        </header>

        <div className="flex flex-col gap-4">
          {/* Appearance */}
          <Section title="Appearance">
            <SettingRow label="Theme" description="Choose how Pronis looks">
              <div className="flex gap-1 p-0.5 rounded-lg" style={{ background: 'var(--color-bg-secondary)' }}>
                {themeOptions.map((opt) => {
                  const isActive = settings.theme === opt.value;
                  return (
                    <button
                      key={opt.value}
                      onClick={() => { updateSettings({ theme: opt.value }); showSaved(); }}
                      className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors cursor-pointer"
                      style={{
                        background: isActive ? 'var(--color-surface)' : 'transparent',
                        color: isActive ? 'var(--color-text)' : 'var(--color-text-tertiary)',
                        boxShadow: isActive ? 'var(--shadow-sm)' : 'none',
                      }}
                    >
                      <opt.icon size={14} />
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            </SettingRow>
            <SettingRow label="Font size">
              <select
                value={settings.fontSize}
                onChange={(e) => { updateSettings({ fontSize: e.target.value as any }); showSaved(); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="small">Small</option>
                <option value="default">Default</option>
                <option value="large">Large</option>
              </select>
            </SettingRow>
            {guestMode === true && (
              <SettingRow label="Show advanced pages" description="Bring back Agents and Cockpit in the sidebar">
                <button
                  role="switch"
                  aria-checked={settings.showAdvancedPages}
                  aria-label="Show advanced pages"
                  onClick={() => { updateSettings({ showAdvancedPages: !settings.showAdvancedPages }); showSaved(); }}
                  className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                  style={{ background: settings.showAdvancedPages ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
                >
                  <span
                    className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                    style={{
                      transform: settings.showAdvancedPages ? 'translateX(20px)' : 'translateX(0)',
                      boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                    }}
                  />
                </button>
              </SettingRow>
            )}
            <SettingRow
              label="Time zone"
              description={`Dates and times in answers use this zone. Now: ${resolveTimeZone(settings.timeZone)} (${utcOffsetLabel(resolveTimeZone(settings.timeZone))})`}
            >
              <select
                aria-label="Time zone"
                value={settings.timeZone}
                onChange={(e) => { updateSettings({ timeZone: e.target.value }); showSaved(); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer max-w-[14rem]"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="">Automatic ({deviceTimeZone()})</option>
                {timeZones.map((zone) => (
                  <option key={zone} value={zone}>{zone}</option>
                ))}
              </select>
            </SettingRow>
          </Section>

          {!phone && <InterfaceSection />}

          {/* Connection */}
          <Section title="Connection">
            <SettingRow label="Server status" description={serverInfo ? `${serverInfo.engine} / ${serverInfo.model}` : 'Not connected'}>
              <div className="flex items-center gap-2">
                <span
                  className="w-2 h-2 rounded-full"
                  style={{ background: healthy === true ? 'var(--color-success)' : healthy === false ? 'var(--color-error)' : 'var(--color-text-tertiary)' }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  {healthy === true ? 'Connected' : healthy === false ? 'Disconnected' : 'Checking...'}
                </span>
              </div>
            </SettingRow>
            {phone && !import.meta.env.VITE_API_URL && (
              <SettingRow label="Friend’s Pronis" description="The address on their Sharing panel, or their website. Changing it restarts the app’s connection.">
                <div className="w-56">
                  <DoorForm initial={savedDoor()} submitLabel="Save" onSaved={() => window.location.reload()} />
                  {doorToken() && (
                    <button
                      type="button"
                      onClick={() => void leaveDoor().then(() => window.location.reload())}
                      className="mt-3 text-xs underline cursor-pointer"
                      style={{ color: 'var(--color-text-secondary)' }}
                    >
                      Sign out of this friend’s Pronis
                    </button>
                  )}
                </div>
              </SettingRow>
            )}
            {!phone && (<>
            <SettingRow label="API URL" description="Set if backend runs on a different port or host">
              <input
                type="text"
                value={settings.apiUrl}
                onChange={(e) => { updateSettings({ apiUrl: e.target.value }); showSaved(); }}
                placeholder="http://localhost:8000"
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              />
            </SettingRow>
            <SettingRow label="API key" description="Required only if the server was started with an API key">
              <input
                type="password"
                value={settings.apiKey}
                onChange={(e) => { updateSettings({ apiKey: e.target.value }); showSaved(); }}
                placeholder="OPENJARVIS_API_KEY"
                autoComplete="off"
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              />
            </SettingRow>
            </>)}
          </Section>

          {!phone && (<>
          {/* Inference source */}
          <Section title="Inference source">
            <SettingRow label="Source" description="Where the app runs models. Applies after restart.">
              <select
                value={srcKind}
                onChange={(e) => { setSrcKind(e.target.value as InferenceSource['kind']); setSrcMsg(''); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
              >
                <option value="ollama">Bundled Ollama (default)</option>
                <option value="custom">Custom OpenAI-compatible server</option>
              </select>
            </SettingRow>
            {srcKind === 'custom' && (
              <>
                <SettingRow label="Server URL" description="e.g. LM Studio: http://localhost:1234/v1">
                  <input type="text" value={customHost} onChange={(e) => { setCustomHost(e.target.value); setSrcMsg(''); }} placeholder="http://localhost:1234/v1"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
                <SettingRow label="Model" description="Model id served by your endpoint">
                  <input type="text" value={customModel} onChange={(e) => { setCustomModel(e.target.value); setSrcMsg(''); }} placeholder="qwen2.5-7b-instruct"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
                <SettingRow label="Server type" description="OpenAI-compatible engine">
                  <select value={customEngine} onChange={(e) => { setCustomEngine(e.target.value); setSrcMsg(''); }}
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
                    <option value="lmstudio">LM Studio</option>
                    <option value="vllm">vLLM</option>
                    <option value="sglang">SGLang</option>
                    <option value="llamacpp">llama.cpp</option>
                    <option value="mlx">MLX</option>
                  </select>
                </SettingRow>
                <SettingRow label="API key (optional)" description="Only if your server requires one">
                  <input type="password" value={customKey} onChange={(e) => { setCustomKey(e.target.value); setSrcMsg(''); }} placeholder="leave blank if none"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
              </>
            )}
            <SettingRow label="" description={srcMsg}>
              <button onClick={saveSource}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{ background: 'var(--color-accent, var(--color-bg-tertiary))', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
                Save inference source
              </button>
            </SettingRow>
          </Section>

          {/* Models */}
          <Section title="Models">
            <SettingRow label="Local models (Ollama)" description="Models available for local inference">
              <OllamaModelList />
            </SettingRow>
            <div className="text-xs mt-2 px-1" style={{ color: 'var(--color-text-tertiary)' }}>
              Run <code className="px-1 py-0.5 rounded text-[11px]" style={{ background: 'var(--color-bg-tertiary)' }}>ollama pull &lt;model-name&gt;</code> in your terminal to add more models
            </div>
            <SettingRow label="Cloud providers" description="Green dot means API key is configured">
              <div className="flex flex-wrap gap-3">
                <CloudProviderStatus label="OpenAI" keyName="OPENAI_API_KEY" />
                <CloudProviderStatus label="Anthropic" keyName="ANTHROPIC_API_KEY" />
                <CloudProviderStatus label="Google" keyName="GEMINI_API_KEY" />
                <CloudProviderStatus label="OpenRouter" keyName="OPENROUTER_API_KEY" />
                <CloudProviderStatus label="Atlas Cloud" keyName="ATLASCLOUD_API_KEY" />
              </div>
            </SettingRow>
          </Section>

          {/* API Keys */}
          <Section title="API Keys">
            <SettingRow label="OpenAI" description="GPT-4, GPT-3.5, etc.">
              <ApiKeyInput keyName="OPENAI_API_KEY" placeholder="sk-..." />
            </SettingRow>
            <SettingRow label="Anthropic" description="Claude models">
              <ApiKeyInput keyName="ANTHROPIC_API_KEY" placeholder="sk-ant-..." />
            </SettingRow>
            <SettingRow label="Google" description="Gemini models">
              <ApiKeyInput keyName="GEMINI_API_KEY" placeholder="AI..." />
            </SettingRow>
            <SettingRow label="OpenRouter" description="Multi-provider routing">
              <ApiKeyInput keyName="OPENROUTER_API_KEY" placeholder="sk-or-..." />
            </SettingRow>
            <SettingRow label="Atlas Cloud" description="Models routed through Atlas Cloud">
              <ApiKeyInput keyName="ATLASCLOUD_API_KEY" placeholder="Atlas Cloud API key" />
            </SettingRow>
          </Section>

          {/* Tools */}
          <Section title="Tools">
            <SettingRow label="Web Search" description="Tavily key for web search tool">
              <ApiKeyInput keyName="TAVILY_API_KEY" placeholder="tvly-..." toolName="web_search" />
            </SettingRow>
          </Section>

          <Section title="Connected services (MCP)">
            <McpServersSection />
          </Section>
          </>)}

          {/* The website: a friend connects their own Google; the phone's sign-in cannot come back. */}
          {phone && !isAndroidApp() && (
            <GoogleConnectSection frame={(body) => <Section title="Google">{body}</Section>} />
          )}

          {/* Memory */}
          <Section title="Memory">
            {/* A friend's desktop engine keeps facts on their computer; the document-store
                knobs below are the owner's and only touch this browser's storage. */}
            {guestMode === true && !phone ? <RememberedFactsSection /> : (<>
            <MemoryStatusRow starting={engineStarting} status={memoryStatus} onRetry={() => { void refreshMemoryStatus(); }} />
            <SettingRow label="Use memory context" description="Automatically inject relevant memories into conversations">
              <button
                role="switch"
                aria-checked={memoryEnabled}
                aria-label="Use memory context"
                onClick={() => {
                  const next = !memoryEnabled;
                  setMemoryEnabled(next);
                  try { localStorage.setItem('openjarvis-memory-enabled', String(next)); } catch {}
                  showSaved();
                }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: memoryEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: memoryEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Memory backend" description="Which retrieval engine to use">
              <select
                value={memoryBackend}
                onChange={(e) => {
                  setMemoryBackend(e.target.value);
                  try { localStorage.setItem('openjarvis-memory-backend', e.target.value); } catch {}
                  showSaved();
                }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="sqlite">sqlite</option>
                <option value="faiss">faiss</option>
                <option value="bm25">bm25</option>
                <option value="colbert">colbert</option>
                <option value="hybrid">hybrid</option>
              </select>
            </SettingRow>
            <SettingRow label="Results to inject" wide description={`${memoryTopK}`}>
              <input
                type="range"
                min="1"
                max="20"
                step="1"
                value={memoryTopK}
                onChange={(e) => {
                  const v = parseInt(e.target.value);
                  setMemoryTopK(v);
                  try { localStorage.setItem('openjarvis-memory-top-k', String(v)); } catch {}
                  showSaved();
                }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Min relevance score" wide description={`${memoryMinScore}`}>
              <input
                type="range"
                min="0"
                max="1"
                step="0.05"
                value={memoryMinScore}
                onChange={(e) => {
                  const v = parseFloat(e.target.value);
                  setMemoryMinScore(v);
                  try { localStorage.setItem('openjarvis-memory-min-score', String(v)); } catch {}
                  showSaved();
                }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Max context tokens" wide description={`${memoryMaxTokens}`}>
              <input
                type="range"
                min="256"
                max="8192"
                step="256"
                value={memoryMaxTokens}
                onChange={(e) => {
                  const v = parseInt(e.target.value);
                  setMemoryMaxTokens(v);
                  try { localStorage.setItem('openjarvis-memory-max-tokens', String(v)); } catch {}
                  showSaved();
                }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            </>)}
          </Section>

          {/* Model defaults */}
          <Section title="Model Defaults">
            <SettingRow label="Temperature" wide description={`${settings.temperature}`}>
              <input
                type="range"
                min="0"
                max="2"
                step="0.1"
                value={settings.temperature}
                onChange={(e) => { updateSettings({ temperature: parseFloat(e.target.value) }); showSaved(); }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Max tokens" wide description={`${settings.maxTokens}`}>
              <input
                type="range"
                min="256"
                max="32768"
                step="256"
                value={settings.maxTokens}
                onChange={(e) => { updateSettings({ maxTokens: parseInt(e.target.value) }); showSaved(); }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Long text hint" wide description={`Warn when a message is over ${settings.pasteLimitTokens} tokens`}>
              <input
                type="range"
                min="1000"
                max="30000"
                step="1000"
                value={settings.pasteLimitTokens}
                onChange={(e) => { updateSettings({ pasteLimitTokens: parseInt(e.target.value) }); showSaved(); }}
                className="w-full sm:w-32 h-8 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
          </Section>

          <PhoneAssistantSection frame={(body) => <Section title="Phone assistant">{body}</Section>} Row={SettingRow} />

          {/* Speech */}
          <Section title="Speech">
            <SettingRow label="Speech-to-Text" description="Enable microphone input for voice dictation">
              <button
                role="switch"
                aria-checked={settings.speechEnabled}
                aria-label="Speech-to-Text"
                onClick={() => { updateSettings({ speechEnabled: !settings.speechEnabled }); showSaved(); }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: settings.speechEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: settings.speechEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Say 'hey jarvis' to start the microphone" description="Leave a short beat after the phrase. The phrase is spotted on this device; nothing is sent until recording starts.">
              <button
                role="switch"
                aria-checked={settings.wakeEnabled}
                aria-label="Say 'hey jarvis' to start the microphone"
                onClick={() => { updateSettings({ wakeEnabled: !settings.wakeEnabled }); showSaved(); }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{ background: settings.wakeEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{ transform: settings.wakeEnabled ? 'translateX(20px)' : 'translateX(0)', boxShadow: '0 1px 3px rgba(0,0,0,0.2)' }}
                />
              </button>
            </SettingRow>
            {settings.wakeEnabled && (
              <>
                <SettingRow label="Stop after quiet" description="Seconds of quiet that end a recording the phrase started and send what you said">
                  <select
                    value={settings.wakeQuietS}
                    aria-label="Stop after N s of quiet"
                    onChange={(e) => { updateSettings({ wakeQuietS: Number(e.target.value) }); showSaved(); }}
                    className="text-xs rounded-md px-2 py-1"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
                  >
                    {QUIET_CHOICES.map((n) => <option key={n} value={n}>Stop after {n} s of quiet</option>)}
                  </select>
                </SettingRow>
                <div className="text-xs px-1" style={{ color: wakeStatus.state === 'error' ? 'var(--color-error)' : 'var(--color-text-tertiary)' }}>
                  {wakeLine(wakeStatus)}
                </div>
              </>
            )}
            {speechControlsShown(guestMode, ttsBackend === null ? null : ttsBackend.available) && (
              <>
              <SettingRow label="Text-to-Speech" description="Show a read-aloud button on assistant replies">
                <button
                  role="switch"
                  aria-checked={settings.voiceOutputEnabled}
                  aria-label="Text-to-Speech"
                  onClick={() => { updateSettings({ voiceOutputEnabled: !settings.voiceOutputEnabled }); showSaved(); }}
                  className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                  style={{
                    background: settings.voiceOutputEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                  }}
                >
                  <span
                    className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                    style={{
                      transform: settings.voiceOutputEnabled ? 'translateX(20px)' : 'translateX(0)',
                      boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                    }}
                  />
                </button>
              </SettingRow>
              <SettingRow label="Speak replies automatically" description="Read every assistant reply aloud as soon as it finishes">
                <button
                  role="switch"
                  aria-checked={settings.voiceAutoplay}
                  aria-label="Speak replies automatically"
                  onClick={() => { updateSettings({ voiceAutoplay: !settings.voiceAutoplay }); showSaved(); }}
                  disabled={!settings.voiceOutputEnabled}
                  className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                  style={{
                    background: settings.voiceAutoplay && settings.voiceOutputEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                    opacity: settings.voiceOutputEnabled ? 1 : 0.4,
                    cursor: settings.voiceOutputEnabled ? 'pointer' : 'default',
                  }}
                >
                  <span
                    className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                    style={{
                      transform: settings.voiceAutoplay && settings.voiceOutputEnabled ? 'translateX(20px)' : 'translateX(0)',
                      boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                    }}
                  />
                </button>
              </SettingRow>
              <SettingRow label="Voice" description="Backend and voice used for spoken replies">
                <div className="flex items-center gap-2">
                  <span
                    className="w-2 h-2 rounded-full"
                    style={{
                      background: ttsBackend?.available ? 'var(--color-success)' : 'var(--color-text-tertiary)',
                    }}
                  />
                  <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                    {ttsBackend === null ? 'Checking...'
                      : ttsBackend.available ? `${ttsBackend.backend}${ttsBackend.voice_id ? ` / ${ttsBackend.voice_id}` : ''}`
                      : 'Not configured'}
                  </span>
                </div>
              </SettingRow>
              </>
            )}
            <SettingRow label="Backend status" description="Requires Whisper, Deepgram, or another speech backend">
              <div className="flex items-center gap-2">
                <span
                  className="w-2 h-2 rounded-full"
                  style={{
                    background: speechBackendAvailable === true ? 'var(--color-success)'
                      : speechBackendAvailable === false ? 'var(--color-text-tertiary)'
                      : 'var(--color-text-tertiary)',
                  }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  {speechBackendAvailable === null ? 'Checking...'
                    : speechBackendAvailable ? 'Available'
                    : engineStarting ? startingText()
                    : 'Not configured'}
                </span>
              </div>
            </SettingRow>
            {!speechBackendAvailable && speechBackendAvailable !== null && !engineStarting && (
              <div className="text-xs mt-2 px-1" style={{ color: 'var(--color-text-tertiary)' }}>
                Set up a speech backend to use voice input.
                See the <a href="https://open-jarvis.github.io/OpenJarvis/user-guide/tools/" target="_blank" rel="noopener noreferrer" style={{ color: 'var(--color-accent)' }}>documentation</a> for details.
              </div>
            )}
          </Section>

          {/* Data */}
          <Section title="Data">
            <SettingRow label="Conversations" description={`${conversations.length} stored locally`}>
              <div className="flex gap-2">
                <button
                  onClick={handleExport}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                  style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--color-bg-tertiary)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'var(--color-bg-secondary)')}
                >
                  <Download size={12} /> Export
                </button>
                <button
                  onClick={handleImport}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                  style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--color-bg-tertiary)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'var(--color-bg-secondary)')}
                >
                  <Upload size={12} /> Import
                </button>
              </div>
            </SettingRow>
            <SettingRow label="Clear all data" description="Permanently delete all conversations">
              <button
                onClick={handleClear}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                style={{
                  color: confirmClear ? 'white' : 'var(--color-error)',
                  background: confirmClear ? 'var(--color-error)' : 'transparent',
                  border: '1px solid var(--color-error)',
                }}
                onMouseEnter={(e) => { if (!confirmClear) e.currentTarget.style.background = 'rgba(220,38,38,0.1)'; }}
                onMouseLeave={(e) => { if (!confirmClear) e.currentTarget.style.background = 'transparent'; }}
              >
                <Trash2 size={12} /> {confirmClear ? 'Click again to confirm' : 'Clear'}
              </button>
            </SettingRow>
          </Section>

          {/* Updates: the website is updated by its host, and a reload loads the new build */}
          {!webBuild() && (
          <Section title="Updates">
            {updaterToggleShown(guestMode) && (
              <SettingRow label="Auto-update" description="Check for new desktop builds automatically every 30 minutes">
                <button
                  onClick={() => handleAutoUpdateToggle(!autoUpdateEnabled)}
                  className="relative inline-flex h-5 w-9 items-center rounded-full transition-colors"
                  style={{ background: autoUpdateEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)' }}
                >
                  <span
                    className="inline-block h-3.5 w-3.5 rounded-full transition-transform"
                    style={{
                      background: 'white',
                      transform: autoUpdateEnabled ? 'translateX(18px)' : 'translateX(2px)',
                    }}
                  />
                </button>
              </SettingRow>
            )}
            <SettingRow label="Check for updates" description="Manually check for a new version right now">
              <button
                onClick={handleCheckNow}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
                style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)', color: 'var(--color-text)', cursor: 'pointer' }}
                disabled={updateCheckState === 'checking'}
              >
                <RefreshCw size={12} className={updateCheckState === 'checking' ? 'animate-spin' : ''} />
                {updateCheckState === 'checking' && 'Checking...'}
                {updateCheckState === 'available' && (apk ? (apkNote || `Update to version ${apk.version}`) : 'Update available — see banner above')}
                {updateCheckState === 'latest' && 'Already up to date'}
                {updateCheckState === 'idle' && 'Check now'}
              </button>
            </SettingRow>
          </Section>
          )}

          {/* About */}
          <Section title="About">
            <div className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
              <p className="mb-2">
                <span className="font-semibold" style={{ color: 'var(--color-text)' }}>Pronis</span>, running on the OpenJarvis engine: programming abstractions for on-device AI.
              </p>
              <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
                Part of Intelligence Per Watt, a research initiative at Stanford SAIL.
              </p>
              {webBuild() && import.meta.env.VITE_BUILD_COMMIT && <BuildCommitLine commit={import.meta.env.VITE_BUILD_COMMIT} />}
              <div className="flex gap-3 mt-3 text-xs">
                <a
                  href="https://openjarvis.stanford.edu/"
                  target="_blank"
                  rel="noopener noreferrer"
                  style={{ color: 'var(--color-accent)' }}
                >
                  Project site
                </a>
                <a
                  href="https://open-jarvis.github.io/OpenJarvis/"
                  target="_blank"
                  rel="noopener noreferrer"
                  style={{ color: 'var(--color-accent)' }}
                >
                  Documentation
                </a>
              </div>
            </div>
          </Section>
        </div>
      </div>
    </div>
  );
}

/** The website only: which public commit of the engine this build came from, so a visitor can rebuild and compare it. */
function BuildCommitLine({ commit }: { commit: string }) {
  const fr = savedLang() === 'fr';
  const full = commit.replace(/-dirty$/, '');
  return (
    <p className="mt-3 text-xs" style={{ color: 'var(--color-text-secondary)' }}>
      {fr ? 'Ce site fait tourner le moteur Pronis open source, commit ' : 'This site runs the open-source Pronis engine, commit '}
      <a href={`https://github.com/pronis/engine/commit/${full}`} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--color-accent)' }}>
        {full.slice(0, 7) + (full === commit ? '' : '-dirty')}
      </a>
      {'. '}
      <a href="/get-started#provenance" style={{ color: 'var(--color-accent)' }}>{fr ? 'Comment le vérifier' : 'How to check it'}</a>
    </p>
  );
}
