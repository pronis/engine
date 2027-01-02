// When a spoken question is over, from the microphone's loudness alone: no model to load, so the
// panel listens the moment it opens.

/** Loudness (RMS, 0 to 1) under which nothing counts as a voice, even in a silent room. */
const MIN_VOICE = 0.012;
/** A voice stands this far over the room's own noise. */
const OVER_NOISE = 2.5;
/** A room louder than this is taken as this loud: a question already begun when the microphone opens is no noise. */
const MAX_NOISE = 0.05;
/** The quietest moment of the last seconds is the room: speech has gaps between its words. */
const NOISE_MS = 4000;
/** Shorter than this is a click or a knock. */
const MIN_SPOKEN_MS = 150;

export type Heard = 'waiting' | 'speaking' | 'done' | 'nothing';

export interface HearingLimits {
  /** quiet after speech that ends the question */
  quietMs: number;
  /** silence from the start after which nobody is asking anything */
  waitMs: number;
  /** the longest question taken */
  maxMs: number;
}

/** Feed it each loudness reading with its time; `done` and `nothing` are final. */
export function createHearing({ quietMs, waitMs, maxMs }: HearingLimits): (rms: number, now: number) => Heard {
  const recent: { at: number; rms: number }[] = [];
  let began: number | null = null;
  let last = 0;
  let spokenMs = 0;
  let voiceAt = 0;
  return (rms, now) => {
    began ??= last = now;
    recent.push({ at: now, rms });
    while (now - recent[0].at > NOISE_MS) recent.shift();
    const noise = Math.min(MAX_NOISE, ...recent.map((r) => r.rms));
    if (rms > Math.max(MIN_VOICE, noise * OVER_NOISE)) {
      spokenMs += now - last;
      voiceAt = now;
    }
    last = now;
    const spoke = spokenMs >= MIN_SPOKEN_MS;
    if (now - began >= maxMs) return spoke ? 'done' : 'nothing';
    if (!spoke) return now - began >= waitMs ? 'nothing' : 'waiting';
    return now - voiceAt >= quietMs ? 'done' : 'speaking';
  };
}

/** The RMS loudness of what an analyser hears right now. */
export function loudness(analyser: AnalyserNode, into: Float32Array<ArrayBuffer>): number {
  analyser.getFloatTimeDomainData(into);
  let sum = 0;
  for (const v of into) sum += v * v;
  return Math.sqrt(sum / into.length);
}
