import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ArrowUp, ArrowUpRight, Keyboard, Mic, Volume2, VolumeX, X } from 'lucide-react';
import { COLOR } from '../components/Avatar/AvatarOrb';
import type { AvatarState } from '../components/Avatar/useAvatarState';
import { useSpeech } from '../hooks/useSpeech';
import { engineUrl } from '../lib/door';
import { stripThinkTags } from '../lib/message-text';
import { useAppStore } from '../lib/store';
import type { TalkApproval } from '../lib/talk';
import { bridge, type Shown } from './bridge';
import { Face } from './Face';
import { createHearing, loudness } from './hearing';
import { openLane, type Lane } from './lanes';
import { Speaker } from './speaker';
import { watchVoice } from './voice';

/** nobody spoke for this long: the microphone closes */
const WAIT_MS = 7000;
const MAX_QUESTION_MS = 90_000;
const HEAR_MS = 50;

type Phase = 'rest' | 'listening' | 'writing' | 'thinking' | 'speaking' | 'locked' | 'no-mic' | 'no-door';

const FACE: Record<Phase, AvatarState> = {
  rest: 'idle', listening: 'listening', writing: 'thinking', thinking: 'thinking', speaking: 'speaking',
  locked: 'idle', 'no-mic': 'warning', 'no-door': 'offline',
};
const LINE: Record<Phase, string> = {
  rest: 'Tap the face to talk', listening: 'Listening', writing: 'Writing down what you said', thinking: 'Thinking',
  speaking: 'Speaking', locked: 'Unlock the phone to talk', 'no-mic': 'Pronis cannot hear you yet', 'no-door': 'Not connected to a Pronis yet',
};
/** What a tap on the face does, for a screen reader and the line under it. */
const TAP: Partial<Record<Phase, string>> = {
  rest: 'Talk', listening: 'Send what I said', thinking: 'Stop the answer', speaking: 'Stop reading and talk',
};

const reason = (err: unknown): string =>
  (err instanceof TypeError || (err as Error)?.name === 'TimeoutError' ? 'Your Pronis does not answer. Check that the computer is on and this phone can reach it.' : err instanceof Error ? err.message : String(err));

/** A call's arguments as lines a person reads; text that is no object stays as it came. */
function readable(detail: string): string {
  try {
    const args: unknown = JSON.parse(detail);
    if (args && typeof args === 'object') return Object.entries(args).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join('\n');
  } catch { /* not JSON, or cut short */ }
  return detail;
}

const first = ({ locked, mic }: Shown): Phase => (locked ? 'locked' : !engineUrl() ? 'no-door' : mic ? 'rest' : 'no-mic');

/** One opening of the assistant panel: it listens at once, answers in text and aloud, then listens for what follows. */
export function Assist({ shown }: { shown: Shown }) {
  const settings = useAppStore((s) => s.settings);
  const [phase, setPhase] = useState<Phase>(() => first(shown));
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState('');
  const [doing, setDoing] = useState('');
  const [note, setNote] = useState('');
  const [approvals, setApprovals] = useState<TalkApproval[]>([]);
  const [typing, setTyping] = useState(false);
  const [draft, setDraft] = useState('');
  /** whether a voice is heard right now; null when nothing here can tell */
  const voice = useRef<boolean | null>(false);
  const [deaf, setDeaf] = useState(false);
  const speech = useSpeech({
    partialSource: (stream) => {
      voice.current = false;
      return watchVoice(stream, (now) => { voice.current = now; setDeaf(now === null); });
    },
  });
  const lane = useRef<Promise<Lane> | null>(null);
  const turn = useRef<AbortController | null>(null);
  const speaker = useRef<Speaker | null>(null);
  const opened = useRef<Lane | null>(null);
  const whole = useRef(true);
  const inField = useRef(false);
  inField.current = typing;
  const gone = useRef(false);
  const words = useRef<HTMLDivElement>(null);
  const { startRecording, stopRecording, cancelRecording, analyserRef } = speech;

  const quiet = useCallback(() => {
    speaker.current?.stop();
    speaker.current = null;
  }, []);

  /** Whose Pronis this is. One that gave no answer is asked again with the next question. */
  const reachLane = useCallback(() => {
    const mine = (lane.current = openLane(() => bridge()?.asked()));
    mine.then((l) => { opened.current = l; }, () => { if (lane.current === mine) lane.current = null; });
    return mine;
  }, []);

  const listen = useCallback(() => {
    turn.current?.abort();
    turn.current = null;
    quiet();
    setApprovals([]);
    setNote('');
    setTyping(false);
    setPhase('listening');
    void startRecording();
  }, [quiet, startRecording]);

  const ask = useCallback(async (text: string, aloud: boolean) => {
    turn.current?.abort();
    const mine = (turn.current = new AbortController());
    const live = () => !gone.current && turn.current === mine;
    quiet();
    setApprovals([]);
    setQuestion(text);
    setAnswer('');
    setDoing('');
    setNote('');
    setPhase('thinking');
    let said = '';
    whole.current = false;
    const rest = () => { if (live()) setPhase('rest'); };
    const voice = aloud ? new Speaker({
      started: () => { if (live()) setPhase('speaking'); },
      ended: (error) => {
        if (!live()) return;
        speaker.current = null;
        if (error) setNote(`Could not read this aloud: ${error}`);
        // The answer may still be coming when its voice fails.
        if (!whole.current) setPhase('thinking');
        else if (error || inField.current) setPhase('rest');
        else listen();
      },
    }) : null;
    speaker.current = voice;
    try {
      await (await (lane.current ?? reachLane())).ask(text, {
        text: (t) => {
          said = stripThinkTags(t);
          if (!live()) return;
          setAnswer(said);
          voice?.feed(said, false);
        },
        status: (line) => { if (live()) setDoing(line); },
        approvals: (rows) => { if (live()) setApprovals(rows); },
      }, mine.signal);
      if (!live()) return;
      whole.current = true;
      setDoing('');
      if (voice && speaker.current === voice) voice.feed(said, true);
      else rest();
    } catch (err) {
      if (!live()) return;
      whole.current = true;
      quiet();
      setDoing('');
      if (!mine.signal.aborted) setNote(reason(err));
      rest();
    } finally {
      if (live()) setApprovals([]);
    }
  }, [listen, quiet, reachLane]);

  const send = useCallback(async () => {
    setPhase('writing');
    try {
      const text = (await stopRecording()).trim();
      if (gone.current) return;
      if (text) return void ask(text, useAppStore.getState().settings.assistSpeak);
      setNote('No words in that. Tap the face and try again.');
      setPhase('rest');
    } catch (err) {
      if (gone.current) return;
      const why = reason(err);
      if (why === 'Speech backend not configured') {
        setNote('This Pronis cannot write down speech yet. Type your question instead.');
        setTyping(true);
      } else setNote(why);
      setPhase('rest');
    }
  }, [ask, stopRecording]);

  // One opening: find out whose Pronis this is while the person is already talking.
  useEffect(() => {
    gone.current = false;
    if (first(shown) === 'locked' || first(shown) === 'no-door') return;
    void reachLane();
    if (shown.mic) listen();
    return () => {
      gone.current = true;
      quiet();
      cancelRecording();
      void lane.current?.then((l) => l.close(), () => {});
    };
  }, [shown, listen, quiet, cancelRecording, reachLane]);

  // The question ends with the quiet after it.
  useEffect(() => {
    if (phase !== 'listening' || !speech.isRecording) return;
    const hear = createHearing({ quietMs: settings.assistQuietS * 1000, waitMs: WAIT_MS, maxMs: MAX_QUESTION_MS });
    const timer = setInterval(() => {
      const heard = hear(voice.current, performance.now());
      if (heard === 'done') void send();
      else if (heard === 'nothing') { cancelRecording(); setPhase('rest'); }
      else return;
      clearInterval(timer);
    }, HEAR_MS);
    return () => clearInterval(timer);
  }, [phase, speech.isRecording, settings.assistQuietS, cancelRecording, send]);

  useEffect(() => {
    if (!speech.error || phase !== 'listening') return;
    setNote(speech.error);
    setPhase('rest');
  }, [speech.error, phase]);

  // Keep the line being written in view, unless the person scrolled up to read.
  useEffect(() => {
    const box = words.current;
    if (box && phase === 'thinking' && box.scrollHeight - box.scrollTop - box.clientHeight < 80) box.scrollTop = box.scrollHeight;
  }, [answer, phase]);

  /** Ends the answer, or only its voice when the text is already whole. */
  const stop = () => {
    turn.current?.abort();
    if (whole.current) { quiet(); setPhase('rest'); }
  };

  const tap = () => {
    if (phase === 'listening') {
      if (speech.isRecording) void send();
    } else if (phase === 'thinking') stop();
    else if (phase === 'speaking' || phase === 'rest') listen();
  };

  const type = () => {
    if (phase === 'listening') { cancelRecording(); setPhase('rest'); }
    setNote('');
    setTyping(true);
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || phase === 'thinking' || phase === 'writing') return;
    setDraft('');
    // Typed in a place where talking is no option: the answer stays silent too.
    void ask(text, false);
  };

  const decide = (id: string, yes: boolean) => {
    setApprovals((rows) => rows.filter((r) => r.id !== id));
    void lane.current?.then((l) => l.decide(id, yes)).catch((err) => setNote(err instanceof Error ? err.message : String(err)));
  };

  const mute = () => {
    const on = !settings.assistSpeak;
    useAppStore.getState().updateSettings({ assistSpeak: on });
    if (!on && (phase === 'speaking' || phase === 'thinking')) { quiet(); setPhase(whole.current ? 'rest' : 'thinking'); }
  };

  const face = FACE[phase];
  const ready = phase !== 'locked' && phase !== 'no-door';
  const line = approvals.length ? 'Waiting for your answer' : (phase === 'thinking' && doing) || (phase === 'listening' && deaf && 'Listening. Tap the face when you are done') || LINE[phase];

  return (
    <div className="assist" data-phase={phase} onClick={(e) => { if (e.target === e.currentTarget) bridge()?.close(); }}>
      <section role="dialog" aria-label="Pronis assistant" className="assist-panel" style={{ '--state': COLOR[face] } as React.CSSProperties}>
        <button type="button" className="assist-tap" onClick={tap} disabled={!TAP[phase]} aria-label={TAP[phase] ?? LINE[phase]}>
          <Face state={face} level={() => {
            if (phase === 'speaking') return speaker.current?.level() ?? 0;
            return analyserRef.current ? loudness(analyserRef.current, LEVELS) : 0;
          }} />
        </button>
        <p role="status" className="assist-line">{line}</p>

        {(question || answer) && (
          <div className="assist-words" ref={words} tabIndex={0} role="region" aria-label="This talk">
            {question && <p className="assist-question">{question}</p>}
            {answer && (
              <div className="prose assist-answer" data-assist-answer>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{answer}</ReactMarkdown>
              </div>
            )}
          </div>
        )}

        {approvals.map((a) => (
          <div key={a.id} className="assist-approval" data-assist-approval={a.id}>
            <p>Allow <strong>{a.what.replace(/_/g, ' ')}</strong>?</p>
            {typeof a.row?.description === 'string' && <p className="assist-detail">{a.row.description}</p>}
            {(a.preview || a.detail) && <p className="assist-detail">{a.preview || readable(a.detail ?? '')}</p>}
            <div>
              <button type="button" onClick={() => decide(a.id, false)}>Deny</button>
              <button type="button" className="assist-go" onClick={() => decide(a.id, true)}>Approve</button>
            </div>
          </div>
        ))}

        {note && <p role="alert" className="assist-note">{note}</p>}
        {phase === 'locked' && (
          <div className="assist-help">
            <button type="button" className="assist-go" onClick={() => bridge()?.unlock()}>Unlock</button>
          </div>
        )}
        {phase === 'no-mic' && !typing && (
          <div className="assist-help">
            <p>Android lets only the app ask for the microphone.</p>
            <button type="button" className="assist-go" onClick={() => bridge()?.askMic()}>Allow the microphone</button>
          </div>
        )}
        {phase === 'no-door' && (
          <div className="assist-help">
            <p>Open the app once and enter the address your Pronis shows under Sharing.</p>
            <button type="button" className="assist-go" onClick={() => bridge()?.open('/')}>Open Pronis</button>
          </div>
        )}

        {ready && typing && (
          <form className="assist-type" onSubmit={submit}>
            <input autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Ask Pronis" aria-label="Ask Pronis" enterKeyHint="send" autoComplete="off" />
            <button type="submit" className="assist-go" aria-label="Send" disabled={!draft.trim() || phase === 'thinking'}><ArrowUp size={20} /></button>
          </form>
        )}
        <footer className="assist-bar">
          {ready && (typing
            ? <button type="button" onClick={shown.mic ? listen : () => bridge()?.askMic()} disabled={phase === 'thinking' || phase === 'writing'} aria-label="Talk instead"><Mic size={20} /></button>
            : <button type="button" onClick={type} aria-label="Type instead"><Keyboard size={20} /></button>)}
          {ready && (
            <button type="button" onClick={mute} aria-pressed={settings.assistSpeak} aria-label="Read answers aloud">
              {settings.assistSpeak ? <Volume2 size={20} /> : <VolumeX size={20} />}
            </button>
          )}
          <span />
          {ready && question && <button type="button" className="assist-open" onClick={() => bridge()?.open(opened.current?.page() ?? '/')}>Open in Pronis<ArrowUpRight size={16} /></button>}
          <button type="button" onClick={() => bridge()?.close()} aria-label="Close"><X size={20} /></button>
        </footer>
      </section>
    </div>
  );
}

const LEVELS = new Float32Array(1024);
