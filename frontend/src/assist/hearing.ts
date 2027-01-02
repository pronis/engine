// When a spoken question is over, from whether a voice is heard (voice.ts) and for how long.

/** Shorter than this is a cough or a knock. */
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

/** Feed it each reading with its time; `done` and `nothing` are final. A null voice means nothing
 * can tell: only the longest length ends the question, and a tap. */
export function createHearing({ quietMs, waitMs, maxMs }: HearingLimits): (voice: boolean | null, now: number) => Heard {
  let began: number | null = null;
  let last = 0;
  let spokenMs = 0;
  let voiceAt = 0;
  return (voice, now) => {
    began ??= last = now;
    if (voice) {
      spokenMs += now - last;
      voiceAt = now;
    }
    last = now;
    const spoke = spokenMs >= MIN_SPOKEN_MS;
    if (now - began >= maxMs) return spoke || voice === null ? 'done' : 'nothing';
    if (voice === null) return 'speaking';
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
