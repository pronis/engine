import { useState, type FormEvent } from 'react';
import { Loader2 } from 'lucide-react';
import { checkDoor, normalizeDoor, saveDoor } from '../lib/door';

/** Where the phone app asks for a friend's Pronis address, at first run and in Settings. The phone has no engine of its own: the door is its only choice. */
export function DoorForm({
  initial = '',
  submitLabel = 'Connect',
  onSaved,
  check = checkDoor,
}: {
  initial?: string;
  submitLabel?: string;
  onSaved: (door: string) => void;
  check?: (door: string) => Promise<string | null>;
}) {
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const door = normalizeDoor(text);
    if (!door) {
      setError('That does not look like an address. It starts with https:// and is shown on your friend’s Sharing panel.');
      return;
    }
    setBusy(true);
    setError('');
    const problem = await check(door);
    setBusy(false);
    if (problem) {
      setError(problem);
      return;
    }
    saveDoor(door);
    onSaved(door);
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
      <input
        aria-label="Friend’s Pronis address"
        type="url"
        required
        autoCapitalize="none"
        autoCorrect="off"
        value={text}
        onChange={(e) => { setText(e.target.value); setError(''); }}
        placeholder="https://friend-box.example:18710"
        className="block w-full px-3 py-2 rounded-lg text-sm outline-none"
        style={{ background: 'var(--color-surface)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
      />
      {error && (
        <div role="alert" className="px-3.5 py-3 rounded-lg text-sm" style={{ color: 'var(--color-error)', border: '1px solid var(--color-border)' }}>
          {error}
        </div>
      )}
      <button
        type="submit"
        disabled={busy || !text.trim()}
        className="w-full py-3 px-4 rounded-xl font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
        style={{ background: 'var(--color-accent)', color: 'white' }}
      >
        {busy && <Loader2 size={16} className="animate-spin" />}
        {busy ? 'Connecting...' : submitLabel}
      </button>
    </form>
  );
}

/** First run of a public phone app: nothing else works until a door is chosen. */
export function DoorSetup({ onSaved }: { onSaved: (door: string) => void }) {
  return (
    <div className="fixed inset-0 flex items-center justify-center" style={{ background: 'var(--color-bg)' }}>
      <div className="w-full max-w-lg px-6">
        <h1 className="text-2xl font-bold mb-2" style={{ color: 'var(--color-text)' }}>Connect to a friend’s Pronis</h1>
        <p className="text-sm mb-6" style={{ color: 'var(--color-text-secondary)' }}>
          This app uses the AI that runs on a friend’s computer. Ask them for their address: it is on their Sharing panel and starts with https://. Your phone also needs Tailscale signed in with the account they added.
        </p>
        <DoorForm onSaved={onSaved} />
      </div>
    </div>
  );
}
