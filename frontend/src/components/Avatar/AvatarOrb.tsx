import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router';
import { useAvatarState } from './useAvatarState';
import type { AvatarState } from './useAvatarState';

// Fixed colours: the orb reads the same in every theme.
const COLOR: Record<AvatarState, string> = {
  idle: '#22d3ee',
  listening: '#22d3ee',
  thinking: '#b794ff',
  speaking: '#f5a524',
  warning: '#ff6b6b',
  offline: '#7a7f87',
};
const LABEL: Record<AvatarState, string> = {
  idle: 'Idle',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  warning: 'Warning',
  offline: 'Offline',
};
/** breathing period in ms; 0 is a still ring */
const PERIOD: Record<AvatarState, number> = {
  idle: 3200,
  listening: 1400,
  thinking: 900,
  speaking: 450,
  warning: 1600,
  offline: 0,
};
const SIZE = { small: 24, large: 64 };

function drawOrb(canvas: HTMLCanvasElement, state: AvatarState, t: number) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const px = canvas.width;
  const r = px / 2;
  const period = PERIOD[state];
  const breathe = period ? 0.5 + 0.5 * Math.sin((t / period) * Math.PI * 2) : 0;
  ctx.clearRect(0, 0, px, px);
  ctx.save();
  ctx.beginPath();
  ctx.arc(r, r, r * 0.78, 0, Math.PI * 2);
  ctx.lineWidth = r * 0.12;
  ctx.strokeStyle = COLOR[state];
  ctx.shadowColor = COLOR[state];
  ctx.shadowBlur = r * (0.35 + 0.35 * breathe);
  ctx.globalAlpha = 0.65 + 0.35 * breathe;
  ctx.stroke();
  ctx.restore();
  const orb = ctx.createRadialGradient(r * 0.72, r * 0.72, r * 0.05, r, r, r * 0.66);
  orb.addColorStop(0, '#2c3038');
  orb.addColorStop(1, '#0a0b0e');
  ctx.beginPath();
  ctx.arc(r, r, r * 0.62, 0, Math.PI * 2);
  ctx.fillStyle = orb;
  ctx.fill();
}

interface AvatarOrbProps {
  size: keyof typeof SIZE;
}

/**
 * A dark orb inside a state-coloured glowing ring: CSS for the halo, one
 * canvas for the ring and orb. Clicking it opens the cockpit.
 */
export function AvatarOrb({ size }: AvatarOrbProps) {
  const state = useAvatarState();
  const navigate = useNavigate();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const px = SIZE[size];
  const color = COLOR[state];

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = px * dpr;
    canvas.height = px * dpr;
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      drawOrb(canvas, state, now - start);
      if (PERIOD[state]) frame = requestAnimationFrame(tick);
    };
    tick(start);
    return () => cancelAnimationFrame(frame);
  }, [state, px]);

  return (
    <button
      data-avatar
      data-avatar-size={size}
      type="button"
      onClick={() => navigate('/cockpit')}
      title={`${LABEL[state]} — open the cockpit`}
      className="flex flex-col items-center gap-1 shrink-0 cursor-pointer"
      style={{ color: 'var(--color-text-secondary)' }}
    >
      <span
        data-avatar-ring
        data-avatar-state={state}
        className="block rounded-full"
        style={{
          width: px,
          height: px,
          boxShadow: `0 0 ${px / 3}px color-mix(in srgb, ${color} 55%, transparent)`,
          transition: 'box-shadow 300ms ease',
        }}
      >
        <canvas ref={canvasRef} aria-hidden="true" className="block rounded-full" style={{ width: px, height: px }} />
      </span>
      <span data-avatar-label className={size === 'small' ? 'sr-only' : 'text-xs'}>
        {LABEL[state]}
      </span>
    </button>
  );
}
