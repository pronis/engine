import { useEffect, useRef } from 'react';
import { drawOrb } from '../components/Avatar/AvatarOrb';
import type { AvatarState } from '../components/Avatar/useAvatarState';

const SIZE = 148;
/** how many past levels the ring holds: at one a frame, a sound takes a third of a second from chin to crown */
const TRAIL = 22;
const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Pronis's face, its ring shaped by the sound it hears or makes. It draws every frame only while there is sound to follow. */
export function Face({ state, level }: { state: AvatarState; level: () => number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const read = useRef(level);
  read.current = level;
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = canvas.height = Math.round(SIZE * dpr);
    const voice: number[] = Array(TRAIL).fill(0);
    const start = performance.now();
    let frame = 0;
    const sound = state === 'listening' || state === 'speaking';
    const draw = (now: number) => {
      // Loudness is heard on a log scale: the root brings a quiet voice up to where it shows.
      const heard = sound ? Math.min(1, Math.sqrt(read.current()) * 1.9) : 0;
      const smooth = voice[0] + (heard - voice[0]) * (heard > voice[0] ? 0.55 : 0.18);
      if (still()) voice.fill(smooth * 0.4);
      else { voice.unshift(smooth); voice.pop(); }
      drawOrb(canvas, state, still() ? 0 : now - start, voice);
      if (sound || state === 'thinking') frame = requestAnimationFrame(draw);
    };
    draw(start);
    return () => cancelAnimationFrame(frame);
  }, [state]);
  return <canvas ref={ref} aria-hidden="true" className="assist-face" style={{ width: SIZE, height: SIZE }} />;
}
