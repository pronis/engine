import { useEffect, useState, type FormEvent } from 'react';
import { Loader2 } from 'lucide-react';
import {
  SIGN_IN_NEEDED, SIGNED_OUT, beginLink, checkDoor, isSiteDoor, needsSignIn, normalizeDoor, saveDoor, savedDoor, signOutDoor, stopLink,
} from '../lib/door';
import { openInBrowser, watchLinkReturn } from '../lib/doorLink';

/** Where the phone app asks for a friend's Pronis address, at first run and in Settings. The phone has no engine of its own: the door is its only choice. */
export function DoorForm({
  initial = '',
  submitLabel = 'Connect',
  onSaved,
  check = checkDoor,
  notice = '',
  begin = beginLink,
  listen = watchLinkReturn,
}: {
  initial?: string;
  submitLabel?: string;
  onSaved: (door: string) => void;
  check?: (door: string) => Promise<string | null>;
  /** Shown above the field, e.g. after the door signed this phone out. */
  notice?: string;
  begin?: (site: string, open: (url: string) => Promise<void>) => Promise<void>;
  listen?: typeof watchLinkReturn;
}) {
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // A friend's website wants a sign-in in the browser: `site` is its address, `waiting` the time until the browser sends the phone back.
  const [site, setSite] = useState('');
  const [waiting, setWaiting] = useState(false);

  useEffect(() => {
    if (!waiting) return;
    let stop: (() => void) | undefined;
    let gone = false;
    void listen(
      (door) => onSaved(door),
      (message) => { setWaiting(false); setError(message); },
    ).then((off) => { if (gone) off(); else stop = off; }).catch(() => {});
    return () => { gone = true; stop?.(); };
  }, [waiting, listen, onSaved]);

  const leavePrevious = async (door: string) => {
    const previous = savedDoor();
    if (previous && previous !== door) await signOutDoor(previous);
  };

  const signIn = async () => {
    setError('');
    try {
      await leavePrevious(site);
      await begin(site, openInBrowser);
      setWaiting(true);
    } catch {
      setError('Could not open your browser. Open it yourself and try again.');
    }
  };

  const cancel = () => { stopLink(); setWaiting(false); };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const door = normalizeDoor(text);
    if (!door) {
      setError('That does not look like an address. It starts with https:// and is shown on your friend’s Sharing panel.');
      return;
    }
    setBusy(true);
    setError('');
    setSite('');
    const problem = await check(door);
    setBusy(false);
    if (problem === SIGN_IN_NEEDED || problem === SIGNED_OUT) {
      if (isSiteDoor(door)) setSite(door);
      setError(problem);
      return;
    }
    if (problem) {
      setError(problem);
      return;
    }
    stopLink();
    await leavePrevious(door);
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
        onChange={(e) => { setText(e.target.value); setError(''); setSite(''); }}
        placeholder="https://friend-box.example"
        className="block w-full px-3 py-2 rounded-lg text-sm outline-none"
        style={{ background: 'var(--color-surface)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
      />
      {notice && !error && (
        <div role="status" className="px-3.5 py-3 rounded-lg text-sm" style={{ color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
          {notice}
        </div>
      )}
      {error && (
        // a website asking for a sign-in is the next step, not a failure; a sign-in that then failed is one
        <div role={needsSignIn(error) ? 'status' : 'alert'} className="px-3.5 py-3 rounded-lg text-sm" style={{ color: needsSignIn(error) ? 'var(--color-text)' : 'var(--color-error)', border: '1px solid var(--color-border)' }}>
          {error}
        </div>
      )}
      {site && !waiting && (
        <button
          type="button"
          onClick={() => void signIn()}
          className="w-full py-3 px-4 rounded-xl font-semibold text-sm cursor-pointer"
          style={{ background: 'var(--color-accent)', color: 'white' }}
        >
          Sign in with Google
        </button>
      )}
      {waiting && (
        <div role="status" className="flex items-center justify-between gap-3 px-3.5 py-3 rounded-lg text-sm" style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
          <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin" />Finish signing in in your browser…</span>
          <button type="button" onClick={cancel} className="underline cursor-pointer">Cancel</button>
        </div>
      )}
      {!site && <button
        type="submit"
        disabled={busy || waiting || !text.trim()}
        className="w-full py-3 px-4 rounded-xl font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
        style={{ background: 'var(--color-accent)', color: 'white' }}
      >
        {busy && <Loader2 size={16} className="animate-spin" />}
        {busy ? 'Connecting...' : submitLabel}
      </button>}
    </form>
  );
}

/** First run of a public phone app: nothing else works until a door is chosen. */
export function DoorSetup({ onSaved, notice = '', initial = '' }: { onSaved: (door: string) => void; notice?: string; initial?: string }) {
  return (
    <div className="fixed inset-0 flex items-center justify-center" style={{ background: 'var(--color-bg)' }}>
      <div className="w-full max-w-lg px-6">
        <h1 className="text-2xl font-bold mb-2" style={{ color: 'var(--color-text)' }}>Connect to a friend’s Pronis</h1>
        <p className="text-sm mb-6" style={{ color: 'var(--color-text-secondary)' }}>
          This app uses the AI that runs on a friend’s computer. Ask them for their address: it starts with https:// and is on their Sharing panel. Either your phone has Tailscale signed in with the account they added, or the address is their website and you sign in there with Google (no Tailscale needed).
        </p>
        <DoorForm onSaved={onSaved} notice={notice} initial={initial} />
      </div>
    </div>
  );
}
