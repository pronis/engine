import { useState, useCallback, useRef, useEffect } from 'react';
import { transcribeAudio } from '../lib/api';
import { registry, useSource } from '../lib/sources';
import { reportListening } from '../components/Avatar/useAvatarState';

export type SpeechState = 'idle' | 'recording' | 'transcribing';

/**
 * A partial-transcript channel: given the open microphone stream, push interim
 * text as it arrives and return a stop function. None is configured today — the
 * server only exposes the one-shot POST /v1/speech/transcribe — so `interim`
 * stays empty and the preview shows the recording state instead. The engine's
 * transcribe_stream is the upgrade path that plugs in here.
 */
export type PartialSource = (stream: MediaStream, onPartial: (text: string) => void) => () => void;

const TICK_MS = 100;

export function useSpeech({ partialSource }: { partialSource?: PartialSource } = {}) {
  const [state, setState] = useState<SpeechState>('idle');
  const [error, setError] = useState<string | null>(null);
  const [interim, setInterim] = useState('');
  const [elapsedMs, setElapsedMs] = useState(0);
  const [level, setLevel] = useState(0);
  const source = useSource('speech');
  const available = source.state === 'ok';
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const stopPartialRef = useRef<(() => void) | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const partialSourceRef = useRef(partialSource);
  partialSourceRef.current = partialSource;

  // The avatar shows "listening" while the microphone is open.
  useEffect(() => {
    if (state !== 'recording') return;
    reportListening(true);
    return () => reportListening(false);
  }, [state]);

  // Elapsed counter and, while the mic is open, the input level for the dots.
  useEffect(() => {
    if (state === 'idle') return;
    const startedAt = Date.now();
    const buf = new Uint8Array(analyserRef.current?.fftSize ?? 0);
    const timer = setInterval(() => {
      setElapsedMs(Date.now() - startedAt);
      const analyser = analyserRef.current;
      if (!analyser || state !== 'recording') return;
      analyser.getByteTimeDomainData(buf);
      let peak = 0;
      for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      setLevel(peak / 128);
    }, TICK_MS);
    return () => clearInterval(timer);
  }, [state]);

  const startRecording = useCallback(async (): Promise<void> => {
    setError(null);
    setInterim('');
    setElapsedMs(0);
    setLevel(0);

    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Microphone not supported in this browser');
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      // Level metering is best effort: a browser without AudioContext still records.
      try {
        const ctx = new AudioContext();
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        ctx.createMediaStreamSource(stream).connect(analyser);
        audioCtxRef.current = ctx;
        analyserRef.current = analyser;
      } catch {
        analyserRef.current = null;
      }

      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };

      recorder.start();
      mediaRecorderRef.current = recorder;
      stopPartialRef.current = partialSourceRef.current?.(stream, setInterim) ?? null;
      setState('recording');
    } catch (err) {
      // A refused permission is the user's call, not a missing backend — say which.
      const name = err instanceof DOMException ? err.name : '';
      setError(
        name === 'NotAllowedError' || name === 'SecurityError'
          ? 'Microphone permission denied'
          : `Microphone unavailable: ${err instanceof Error ? err.message : String(err)}`,
      );
      setState('idle');
    }
  }, []);

  const stopRecording = useCallback(async (): Promise<string> => {
    return new Promise((resolve, reject) => {
      const recorder = mediaRecorderRef.current;
      if (!recorder || recorder.state !== 'recording') {
        reject(new Error('Not recording'));
        return;
      }

      recorder.onstop = async () => {
        setState('transcribing');
        setLevel(0);
        stopPartialRef.current?.();
        stopPartialRef.current = null;

        // Stop all audio tracks
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        analyserRef.current = null;
        void audioCtxRef.current?.close();
        audioCtxRef.current = null;

        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        chunksRef.current = [];

        try {
          const result = await transcribeAudio(blob);
          setState('idle');
          setInterim('');
          resolve(result.text);
        } catch (err) {
          setState('idle');
          setInterim('');
          const msg = err instanceof Error ? err.message : 'Transcription failed';
          setError(msg);
          // A failed one-shot is the earliest sign the backend went away; re-probe now rather than at the next poll.
          void registry.refresh('speech');
          reject(err);
        }
      };

      recorder.stop();
    });
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return {
    state,
    error,
    clearError,
    available,
    source,
    interim,
    elapsedMs,
    level,
    startRecording,
    stopRecording,
    isRecording: state === 'recording',
    isTranscribing: state === 'transcribing',
  };
}
