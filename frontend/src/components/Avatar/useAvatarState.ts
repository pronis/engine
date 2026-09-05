import { useSyncExternalStore } from 'react';
import { useAppStore } from '../../lib/store';
import { useSourceRegistry } from '../../lib/sources';

export type AvatarState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'warning' | 'offline';

export interface AvatarInputs {
  /** the `api` source is offline — the backend itself is gone */
  apiOffline: boolean;
  /** any source is offline */
  anyOffline: boolean;
  /** TTS audio is playing */
  speaking: boolean;
  /** the microphone is recording */
  listening: boolean;
  /** a response is streaming */
  thinking: boolean;
}

/** Priority: offline > warning > speaking > listening > thinking > idle. */
export function avatarStateFrom(i: AvatarInputs): AvatarState {
  if (i.apiOffline) return 'offline';
  if (i.anyOffline) return 'warning';
  if (i.speaking) return 'speaking';
  if (i.listening) return 'listening';
  if (i.thinking) return 'thinking';
  return 'idle';
}

// Speaking and listening live in component state (AudioPlayer, useSpeech), so
// those publish here; counters rather than booleans so two players never
// cancel each other out.
interface Signals {
  speaking: number;
  listening: number;
}
let signals: Signals = { speaking: 0, listening: 0 };
const listeners = new Set<() => void>();

function bump(key: keyof Signals, on: boolean) {
  signals = { ...signals, [key]: Math.max(0, signals[key] + (on ? 1 : -1)) };
  listeners.forEach((l) => l());
}
export const reportSpeaking = (on: boolean) => bump('speaking', on);
export const reportListening = (on: boolean) => bump('listening', on);

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
const getSignals = () => signals;

export function useAvatarState(): AvatarState {
  const thinking = useAppStore((s) => s.streamState.isStreaming);
  const statuses = useSourceRegistry();
  const sig = useSyncExternalStore(subscribe, getSignals, getSignals);
  return avatarStateFrom({
    apiOffline: statuses.some((s) => s.id === 'api' && s.state === 'offline'),
    anyOffline: statuses.some((s) => s.state === 'offline'),
    speaking: sig.speaking > 0,
    listening: sig.listening > 0,
    thinking,
  });
}
