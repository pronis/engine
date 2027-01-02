import { useEffect, useState, type ComponentType, type ReactNode } from 'react';
import { assistantBridge } from '../lib/assistant';
import { useAppStore } from '../lib/store';

/** Seconds of quiet that end a spoken question. */
const QUIET_S = [1, 1.5, 2, 3, 4];

const field = { background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' };

/** Settings, "Phone assistant": whether the long press opens Pronis, and how its panel listens and answers. */
export function PhoneAssistantSection({ frame, Row }: {
  frame: (body: ReactNode) => ReactNode;
  Row: ComponentType<{ label: string; description?: string; children: ReactNode }>;
}) {
  const android = assistantBridge();
  const [status, setStatus] = useState(() => android?.status());
  const [mic, setMic] = useState(() => !!android?.mic());
  const settings = useAppStore((s) => s.settings);
  const update = useAppStore((s) => s.updateSettings);
  // Both are changed on Android's own pages: read them again on the way back.
  useEffect(() => {
    const read = () => { setStatus(assistantBridge()?.status()); setMic(!!assistantBridge()?.mic()); };
    document.addEventListener('visibilitychange', read);
    window.addEventListener('focus', read);
    return () => { document.removeEventListener('visibilitychange', read); window.removeEventListener('focus', read); };
  }, []);
  if (!android || !status || status === 'unsupported') return null;
  return frame(
    <>
      <Row
        label={status === 'on' ? 'Pronis is your phone’s assistant' : 'Use Pronis as the phone’s assistant'}
        description={status === 'on'
          ? 'Hold the power button, or swipe up from a bottom corner, to talk over any app.'
          : 'Android asks you to pick it: open the page, tap “Default digital assistant app”, then Pronis.'}
      >
        <button type="button" onClick={() => android.choose()} className="text-xs rounded-md px-3 py-2 cursor-pointer" style={field}>
          {status === 'on' ? 'Change' : 'Choose'}
        </button>
      </Row>
      {!mic && (
        <Row label="Microphone" description="The assistant needs it to hear you.">
          <button type="button" onClick={() => android.askMic()} className="text-xs rounded-md px-3 py-2 cursor-pointer" style={field}>Allow</button>
        </Row>
      )}
      <Row label="Read answers aloud" description="Answers to spoken questions. A typed question is answered in text.">
        <button
          role="switch"
          aria-checked={settings.assistSpeak}
          aria-label="Read answers aloud"
          onClick={() => update({ assistSpeak: !settings.assistSpeak })}
          className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
          style={{ background: settings.assistSpeak ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
        >
          <span
            className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
            style={{ transform: settings.assistSpeak ? 'translateX(20px)' : 'translateX(0)', boxShadow: '0 1px 3px rgba(0,0,0,0.2)' }}
          />
        </button>
      </Row>
      <Row label="Send after quiet" description="How long a pause ends your question">
        <select
          value={settings.assistQuietS}
          aria-label="Send after quiet"
          onChange={(e) => update({ assistQuietS: Number(e.target.value) })}
          className="text-xs rounded-md px-2 py-1"
          style={field}
        >
          {QUIET_S.map((n) => <option key={n} value={n}>{n} s</option>)}
        </select>
      </Row>
    </>,
  );
}
