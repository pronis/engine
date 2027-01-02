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
  // Counts starts and cancels: a microphone that opens after its recording was called off is closed again.
  const turnRef = useRef(0);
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

  const closeMic = useCallback(() => {
    stopPartialRef.current?.();
    stopPartialRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    analyserRef.current = null;
    void audioCtxRef.current?.close();
    audioCtxRef.current = null;
  }, []);

  const startRecording = useCallback(async (): Promise<void> => {
    const turn = ++turnRef.current;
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
      if (turn !== turnRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;

      // Level metering is best effort: a browser without AudioContext still records.
      try {
        const ctx = new AudioContext();
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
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
      if (turn !== turnRef.current) return;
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
        closeMic();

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
  }, [closeMic]);

  /** Close the microphone and drop what it heard: nothing is sent. */
  const cancelRecording = useCallback(() => {
    turnRef.current++;
    const recorder = mediaRecorderRef.current;
    if (!recorder || recorder.state !== 'recording') return;
    recorder.onstop = null;
    recorder.stop();
    chunksRef.current = [];
    closeMic();
    setLevel(0);
    setState('idle');
  }, [closeMic]);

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
    /** the open microphone's analyser, for a caller that reads the sound itself */
    analyserRef,
    startRecording,
    stopRecording,
    cancelRecording,
    isRecording: state === 'recording',
    isTranscribing: state === 'transcribing',
  };
}
