import { useReducer, useState, type FormEvent } from 'react';
import { ArrowLeft, Cpu, Download, Loader2, Server, ShieldCheck, Users } from 'lucide-react';
import {
  resetInferenceSource,
  stageInferenceSource,
  startBackend,
  type InferenceSource,
} from '../lib/api';
import { doorModel, forgetDesktopDoorToken, isSiteDoor, needsSignIn, normalizeDoor } from '../lib/door';

export type InferenceSetupStep = 'choose' | 'ollama' | 'custom' | 'friend';
export type InferenceSetupAction = 'choose_ollama' | 'choose_custom' | 'choose_friend' | 'back';
export type InferenceSourceSubmission = InferenceSource & { apiKey?: string };

/** Pure navigation state: merely inspecting a source can never start setup. */
export function inferenceSetupReducer(
  state: InferenceSetupStep,
  action: InferenceSetupAction,
): InferenceSetupStep {
  switch (action) {
    case 'choose_ollama':
      return 'ollama';
    case 'choose_custom':
      return 'custom';
    case 'choose_friend':
      return 'friend';
    case 'back':
      return 'choose';
    default:
      return state;
  }
}

/**
 * Persist first, start second. Dependency injection keeps the consent boundary
 * directly testable without a Tauri runtime.
 */
export async function persistAndStartInferenceSource(
  source: InferenceSourceSubmission,
  persist: (value: InferenceSourceSubmission) => Promise<void> = stageInferenceSource,
  start: () => Promise<void> = startBackend,
  rollback: () => Promise<void> = resetInferenceSource,
): Promise<void> {
  let persisted = false;
  try {
    await persist(source);
    persisted = true;
    // A new source is saved: the webview re-reads which token, if any, belongs to it.
    forgetDesktopDoorToken();
    await start();
  } catch (error) {
    if (persisted) {
      await rollback().catch(() => {});
    }
    forgetDesktopDoorToken();
    throw error;
  }
}

function SetupFrame({ children }: { children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 flex items-center justify-center" style={{ background: 'var(--color-bg)' }}>
      <div className="w-full max-w-lg px-6">
        <div className="text-center mb-8">
          <div
            className="w-16 h-16 rounded-2xl flex items-center justify-center mx-auto mb-4"
            style={{ background: 'var(--color-accent-subtle)', color: 'var(--color-accent)' }}
          >
            <Cpu size={32} />
          </div>
          <h1 className="text-2xl font-bold mb-1" style={{ color: 'var(--color-text)' }}>
            Choose your inference source
          </h1>
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
            Nothing is installed, started, or downloaded until you confirm a choice.
          </p>
        </div>
        <div
          className="p-6 rounded-2xl"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
        >
          {children}
        </div>
      </div>
    </div>
  );
}

export function InferenceSourceChooser({
  onChoose,
}: {
  onChoose: (source: 'ollama' | 'custom' | 'friend') => void;
}) {
  return (
    <SetupFrame>
      <div className="flex flex-col gap-3">
        <button
          type="button"
          onClick={() => onChoose('ollama')}
          className="flex items-start gap-4 p-4 rounded-xl text-left transition-all cursor-pointer"
          style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
        >
          <Cpu size={22} className="shrink-0 mt-0.5" style={{ color: 'var(--color-accent)' }} />
          <span>
            <span className="block text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
              Local Ollama
            </span>
            <span className="block text-xs mt-1" style={{ color: 'var(--color-text-secondary)' }}>
              Run models on this computer. Requires a separate confirmation before Ollama starts or a model downloads.
            </span>
          </span>
        </button>
        <button
          type="button"
          onClick={() => onChoose('friend')}
          className="flex items-start gap-4 p-4 rounded-xl text-left transition-all cursor-pointer"
          style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
        >
          <Users size={22} className="shrink-0 mt-0.5" style={{ color: 'var(--color-accent)' }} />
          <span>
            <span className="block text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
              A friend's Pronis
            </span>
            <span className="block text-xs mt-1" style={{ color: 'var(--color-text-secondary)' }}>
              Use the AI that runs on a friend's computer. Nothing is installed or downloaded here. You need their address: Tailscale, or their website to sign in with.
            </span>
          </span>
        </button>
        <button
          type="button"
          onClick={() => onChoose('custom')}
          className="flex items-start gap-4 p-4 rounded-xl text-left transition-all cursor-pointer"
          style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
        >
          <Server size={22} className="shrink-0 mt-0.5" style={{ color: 'var(--color-accent)' }} />
          <span>
            <span className="block text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
              OpenAI-compatible server
            </span>
            <span className="block text-xs mt-1" style={{ color: 'var(--color-text-secondary)' }}>
              Connect to LM Studio, vLLM, SGLang, llama.cpp, MLX, or another compatible endpoint. Ollama stays off.
            </span>
          </span>
        </button>
      </div>
    </SetupFrame>
  );
}

function BackButton({ onClick, label = 'Back', disabled = false }: { onClick: () => void; label?: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="flex items-center gap-1.5 text-sm mb-5 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
      style={{ color: 'var(--color-text-secondary)' }}
    >
      <ArrowLeft size={15} />
      {label}
    </button>
  );
}

export function InferenceRecoveryButton({
  recovering,
  onChange,
}: {
  recovering: boolean;
  onChange: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onChange}
      disabled={recovering}
      className="w-full mt-4 py-2.5 px-4 rounded-xl text-sm font-medium cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
      style={{
        color: 'var(--color-text-secondary)',
        border: '1px solid var(--color-border)',
        background: 'var(--color-surface)',
      }}
    >
      {recovering ? 'Stopping setup...' : 'Change inference source'}
    </button>
  );
}

export function OllamaConsent({
  onBack,
  onConfirm,
  busy = false,
  error = '',
}: {
  onBack: () => void;
  onConfirm: () => void;
  busy?: boolean;
  error?: string;
}) {
  return (
    <SetupFrame>
      <BackButton onClick={onBack} disabled={busy} />
      <div className="flex items-start gap-3 mb-5">
        <Download size={22} className="shrink-0 mt-0.5" style={{ color: 'var(--color-accent)' }} />
        <div>
          <h2 className="text-base font-semibold mb-1" style={{ color: 'var(--color-text)' }}>
            Allow local model setup?
          </h2>
          <p className="text-sm leading-relaxed" style={{ color: 'var(--color-text-secondary)' }}>
            Pronis will start Ollama and may download one model selected for this computer. Model downloads can use several gigabytes of disk space and network data.
          </p>
        </div>
      </div>
      <div
        className="flex items-start gap-2.5 px-3.5 py-3 rounded-lg text-xs mb-5"
        style={{ background: 'var(--color-accent-subtle)', color: 'var(--color-text-secondary)' }}
      >
        <ShieldCheck size={16} className="shrink-0" style={{ color: 'var(--color-accent)' }} />
        Going back leaves Ollama stopped and does not save this choice.
      </div>
      {error && <SetupError message={error} />}
      <button
        type="button"
        onClick={onConfirm}
        disabled={busy}
        className="w-full py-3 px-4 rounded-xl font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-70"
        style={{ background: 'var(--color-accent)', color: 'white' }}
      >
        {busy && <Loader2 size={16} className="animate-spin" />}
        {busy ? 'Starting local setup...' : 'Use Ollama and continue'}
      </button>
    </SetupFrame>
  );
}

function SetupError({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="px-3.5 py-3 rounded-lg text-sm mb-4"
      style={{
        background: 'color-mix(in srgb, var(--color-error) 10%, transparent)',
        border: '1px solid color-mix(in srgb, var(--color-error) 20%, transparent)',
        color: 'var(--color-error)',
      }}
    >
      {message}
    </div>
  );
}

export function CustomEndpointSetup({
  onCancel,
  onConfirm,
  busy = false,
  error = '',
}: {
  onCancel: () => void;
  onConfirm: (source: InferenceSourceSubmission) => void;
  busy?: boolean;
  error?: string;
}) {
  const [host, setHost] = useState('http://localhost:1234/v1');
  const [model, setModel] = useState('');
  const [engine, setEngine] = useState('lmstudio');
  const [apiKey, setApiKey] = useState('');

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onConfirm({
      kind: 'custom',
      host: host.trim(),
      model: model.trim(),
      engine,
      apiKey: apiKey.trim() || undefined,
    });
  };

  const fieldStyle = {
    background: 'var(--color-surface)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };

  return (
    <SetupFrame>
      <BackButton onClick={onCancel} label="Cancel" disabled={busy} />
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div>
          <h2 className="text-base font-semibold mb-1" style={{ color: 'var(--color-text)' }}>
            Connect your server
          </h2>
          <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            Pronis will connect only after you submit this form. Ollama will not start or download models.
          </p>
        </div>
        <label className="text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
          Server URL
          <input
            aria-label="Server URL"
            type="url"
            required
            value={host}
            onChange={(event) => setHost(event.target.value)}
            className="block w-full mt-1.5 px-3 py-2 rounded-lg text-sm outline-none"
            style={fieldStyle}
          />
        </label>
        <label className="text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
          Model ID
          <input
            aria-label="Model ID"
            type="text"
            required
            value={model}
            onChange={(event) => setModel(event.target.value)}
            placeholder="qwen2.5-7b-instruct"
            className="block w-full mt-1.5 px-3 py-2 rounded-lg text-sm outline-none"
            style={fieldStyle}
          />
        </label>
        <label className="text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
          Server type
          <select
            aria-label="Server type"
            value={engine}
            onChange={(event) => setEngine(event.target.value)}
            className="block w-full mt-1.5 px-3 py-2 rounded-lg text-sm outline-none"
            style={fieldStyle}
          >
            <option value="lmstudio">LM Studio</option>
            <option value="vllm">vLLM</option>
            <option value="sglang">SGLang</option>
            <option value="llamacpp">llama.cpp</option>
            <option value="mlx">MLX</option>
          </select>
        </label>
        <label className="text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
          API key (optional)
          <input
            aria-label="API key"
            type="password"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            autoComplete="off"
            className="block w-full mt-1.5 px-3 py-2 rounded-lg text-sm outline-none"
            style={fieldStyle}
          />
        </label>
        {error && <SetupError message={error} />}
        <button
          type="submit"
          disabled={busy || !host.trim() || !model.trim()}
          className="w-full py-3 px-4 rounded-xl font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
          style={{ background: 'var(--color-accent)', color: 'white' }}
        >
          {busy && <Loader2 size={16} className="animate-spin" />}
          {busy ? 'Connecting...' : 'Save and connect'}
        </button>
      </form>
    </SetupFrame>
  );
}

/** The source a friend's address becomes, or the plain-English reason it cannot. The same source a guest build starts on: the generic OpenAI-compatible engine at the door. */
export async function friendSource(
  text: string,
  readModel: (door: string) => Promise<string>,
): Promise<{ source: InferenceSourceSubmission } | { problem: string } | { signIn: string; problem: string }> {
  const door = normalizeDoor(text);
  if (!door) {
    return { problem: "That does not look like an address. It starts with https:// and is shown on your friend's Sharing panel." };
  }
  try {
    const model = await readModel(door);
    return { source: { kind: 'custom', host: door, model, engine: 'lmstudio', door: true } };
  } catch (err) {
    const problem = err instanceof Error ? err.message : String(err);
    // A friend's website, not a tailnet door: the way in is a sign-in in the browser.
    return needsSignIn(problem) && isSiteDoor(door) ? { signIn: door, problem } : { problem };
  }
}

async function linkDoor(door: string): Promise<void> {
  const { invoke } = await import('@tauri-apps/api/core');
  try {
    await invoke('link_door', { door });
  } catch (e) {
    throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : 'The sign-in did not finish.');
  } finally {
    forgetDesktopDoorToken();
  }
}

async function cancelLink(): Promise<void> {
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    await invoke('cancel_link_door');
  } catch {
    // nothing is waiting, or not in the desktop app
  }
}

/** While a sign-in is offered or under way it is the one action: Connect comes back when the address changes. */
export function FriendDoorActions({
  signIn, waiting, reading, busy, disabled, onSignIn, onCancelSignIn,
}: {
  signIn: string;
  waiting: boolean;
  reading: boolean;
  busy: boolean;
  disabled: boolean;
  onSignIn: () => void;
  onCancelSignIn: () => void;
}) {
  if (waiting) {
    return (
      <div role="status" className="flex items-center justify-between gap-3 px-3.5 py-3 rounded-lg text-sm" style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
        <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin" />Finish signing in in your browser…</span>
        <button type="button" onClick={onCancelSignIn} className="underline cursor-pointer">Cancel</button>
      </div>
    );
  }
  if (signIn) {
    return (
      <button
        type="button"
        onClick={onSignIn}
        className="w-full py-3 px-4 rounded-xl font-semibold text-sm cursor-pointer"
        style={{ background: 'var(--color-accent)', color: 'white' }}
      >
        Sign in with Google
      </button>
    );
  }
  return (
    <button
      type="submit"
      disabled={disabled}
      className="w-full py-3 px-4 rounded-xl font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
      style={{ background: 'var(--color-accent)', color: 'white' }}
    >
      {(busy || reading) && <Loader2 size={16} className="animate-spin" />}
      {reading ? 'Looking for your friend...' : busy ? 'Connecting...' : 'Connect'}
    </button>
  );
}

export function FriendDoorSetup({
  onCancel,
  onConfirm,
  busy = false,
  error = '',
  readModel = doorModel,
  link = linkDoor,
  cancel = cancelLink,
}: {
  onCancel: () => void;
  onConfirm: (source: InferenceSourceSubmission) => void;
  busy?: boolean;
  error?: string;
  readModel?: (door: string) => Promise<string>;
  link?: (door: string) => Promise<void>;
  cancel?: () => Promise<void>;
}) {
  const [text, setText] = useState('');
  const [reading, setReading] = useState(false);
  const [problem, setProblem] = useState('');
  // The address is a friend's website: the person signs in there, in the browser, then the read runs again with the token.
  const [signIn, setSignIn] = useState('');
  const [waiting, setWaiting] = useState(false);

  const read = async () => {
    setReading(true);
    setProblem('');
    const result = await friendSource(text, readModel);
    setReading(false);
    if ('source' in result) {
      setSignIn('');
      onConfirm(result.source);
    } else {
      setSignIn('signIn' in result ? result.signIn : '');
      setProblem(result.problem);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    // Enter in the address field submits even with no Connect button shown.
    if (waiting || signIn || reading) return;
    void read();
  };

  const signInNow = async () => {
    setWaiting(true);
    setProblem('');
    try {
      await link(signIn);
    } catch (err) {
      setWaiting(false);
      setProblem(err instanceof Error ? err.message : String(err));
      return;
    }
    setWaiting(false);
    await read();
  };

  return (
    <SetupFrame>
      <BackButton onClick={() => { void cancel(); onCancel(); }} label="Cancel" disabled={busy || reading} />
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div>
          <h2 className="text-base font-semibold mb-1" style={{ color: 'var(--color-text)' }}>
            Connect to a friend's Pronis
          </h2>
          <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            Your friend shows their address on their Sharing panel. If it is their website, you sign in with Google in your browser (no Tailscale needed); otherwise Tailscale must be signed in on this computer with the account they added. Nothing is installed or downloaded.
          </p>
        </div>
        <label className="text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
          Your friend's address
          <input
            aria-label="Friend's address"
            type="url"
            required
            autoCapitalize="none"
            value={text}
            onChange={(event) => { setText(event.target.value); setProblem(''); setSignIn(''); }}
            placeholder="https://friend-box.example"
            className="block w-full mt-1.5 px-3 py-2 rounded-lg text-sm outline-none"
            style={{ background: 'var(--color-surface)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
          />
        </label>
        {(problem || error) && <SetupError message={problem || error} />}
        <FriendDoorActions
          signIn={signIn}
          waiting={waiting}
          reading={reading}
          busy={busy}
          disabled={busy || reading || waiting || !text.trim()}
          onSignIn={() => void signInNow()}
          onCancelSignIn={() => void cancel()}
        />
      </form>
    </SetupFrame>
  );
}

export function InferenceSourceSetup({ onStarted }: { onStarted: () => void }) {
  const [step, dispatch] = useReducer(inferenceSetupReducer, 'choose');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const begin = async (source: InferenceSourceSubmission) => {
    setBusy(true);
    setError('');
    try {
      await persistAndStartInferenceSource(source);
      onStarted();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  if (step === 'ollama') {
    return (
      <OllamaConsent
        busy={busy}
        error={error}
        onBack={() => dispatch('back')}
        onConfirm={() => void begin({ kind: 'ollama' })}
      />
    );
  }
  if (step === 'custom') {
    return (
      <CustomEndpointSetup
        busy={busy}
        error={error}
        onCancel={() => dispatch('back')}
        onConfirm={(source) => void begin(source)}
      />
    );
  }
  if (step === 'friend') {
    return (
      <FriendDoorSetup
        busy={busy}
        error={error}
        onCancel={() => dispatch('back')}
        onConfirm={(source) => void begin(source)}
      />
    );
  }
  return (
    <InferenceSourceChooser
      onChoose={(source) =>
        dispatch(source === 'ollama' ? 'choose_ollama' : source === 'friend' ? 'choose_friend' : 'choose_custom')}
    />
  );
}
