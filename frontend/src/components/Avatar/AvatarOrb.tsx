import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router';
import { useAvatarState } from './useAvatarState';
import type { AvatarState } from './useAvatarState';

// Fixed colours: the orb reads the same in every theme.
export const COLOR: Record<AvatarState, string> = {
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
/** breathing period in ms; 0 is a still ring. A state that can last for hours (at rest, a source down) only blinks: a breathing ring redraws the screen all day. */
const PERIOD: Record<AvatarState, number> = {
  idle: 0,
  listening: 1400,
  thinking: 900,
  speaking: 450,
  warning: 0,
  offline: 0,
};
const SIZE = { small: 24, medium: 36, large: 64 };

/** the reference body caps its idle animation at 20 frames a second (`IDLE_TICK_MS`): a canvas frame is costly under WebKitGTK */
const FRAME_MS = 50;
/** below this orb radius (device px) the faint inner circles and eye halos are noise */
const DETAIL_MIN_R = 16;
const BLINK_PERIOD = 5500;
const BLINK_START = 0.72;
const BLINK_END = 0.92;

/** 1 open, down to ~0.06 at the pinch of a blink, the reference body's own cycle */
function blinkScale(t: number): number {
  const p = (t % BLINK_PERIOD) / BLINK_PERIOD;
  if (p < BLINK_START || p > BLINK_END) return 1;
  return 1 - 0.94 * (1 - Math.abs(p - 0.82) / 0.1);
}

/** ms until the face next looks different; null when it never does */
export function nextFrameIn(state: AvatarState, t: number): number | null {
  if (state === 'offline') return null;
  if (PERIOD[state]) return FRAME_MS;
  const p = (t % BLINK_PERIOD) / BLINK_PERIOD;
  if (p >= BLINK_START && p <= BLINK_END) return FRAME_MS;
  return ((p < BLINK_START ? BLINK_START : 1 + BLINK_START) - p) * BLINK_PERIOD;
}

function ellipse(ctx: CanvasRenderingContext2D, x: number, y: number, rx: number, ry: number, fill: string) {
  ctx.beginPath();
  ctx.ellipse(x, y, rx, Math.max(ry, 0.4), 0, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
}

/** One mouth per state, in the ring colour; geometry in units of `s` (orb radius / 31). */
function drawMouth(ctx: CanvasRenderingContext2D, state: AvatarState, rgb: string, c: number, s: number, t: number, thick: number, loud?: number) {
  const y = c + 14.5 * s;
  ctx.save();
  ctx.lineCap = 'round';
  ctx.strokeStyle = rgb;
  ctx.fillStyle = rgb;
  if (state === 'listening') {
    ctx.globalAlpha = 0.7;
    ctx.lineWidth = 1.8 * s * thick;
    ctx.beginPath();
    ctx.moveTo(c - 9 * s, y - 0.5 * s);
    ctx.quadraticCurveTo(c, y + 6.5 * s, c + 9 * s, y - 0.5 * s);
    ctx.stroke();
  } else if (state === 'thinking') {
    for (let i = 0; i < 3; i++) {
      const ph = ((t / 1000 + i * 0.2) % 1.2) / 1.2;
      const hop = ph < 0.5 ? -4 * s * Math.sin(ph * 2 * Math.PI) : 0;
      ellipse(ctx, c + (i - 1) * 7 * s, y + hop, 2 * s * thick, 2 * s * thick, rgb);
    }
  } else if (state === 'speaking') {
    for (let i = 0; i < 5; i++) {
      const wob = 0.65 + 0.35 * Math.sin((t / 1000) * 7 + i * 1.7);
      const h = Math.max(2.5 * s, 12 * s * [0.55, 0.85, 1, 0.8, 0.5][i] * wob * (loud === undefined ? 1 : 0.15 + 1.25 * loud));
      const w = 3 * s * thick;
      ctx.globalAlpha = 0.85;
      ctx.beginPath();
      ctx.roundRect(c + (i - 2) * 5.5 * s - w / 2, y + s - h / 2, w, h, w / 2);
      ctx.fill();
    }
  } else {
    // idle, warning, offline: a flat line, brighter when it warns
    ctx.globalAlpha = state === 'warning' ? 0.8 : state === 'offline' ? 0.25 : 0.4;
    ctx.lineWidth = 1.5 * s * thick;
    ctx.beginPath();
    ctx.moveTo(c - 6 * s, y);
    ctx.lineTo(c + 6 * s, y);
    ctx.stroke();
  }
  ctx.restore();
}

/** The ring as the sound heard or spoken shapes it: the newest level leaves the chin and runs up both sides to the crown. */
function voiceRing(ctx: CanvasRenderingContext2D, r: number, voice: readonly number[]) {
  const points = 120;
  ctx.beginPath();
  for (let i = 0; i <= points; i++) {
    const fromChin = Math.abs(i / points - 0.5) * 2; // 1 at the chin, 0 at the crown
    const at = (1 - fromChin) * (voice.length - 1);
    const low = Math.floor(at);
    const v = voice[low] + ((voice[low + 1] ?? voice[low]) - voice[low]) * (at - low);
    const a = Math.PI / 2 + (i / points) * Math.PI * 2;
    const d = r * (0.72 + 0.2 * v);
    ctx.lineTo(r + Math.cos(a) * d, r + Math.sin(a) * d);
  }
  ctx.closePath();
}

/** `voice` (newest level first, 0 to 1): the glow, the ring and the mouth follow it instead of the clock. */
export function drawOrb(canvas: HTMLCanvasElement, state: AvatarState, t: number, voice?: readonly number[]) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const px = canvas.width;
  const r = px / 2;
  const period = PERIOD[state];
  const breathe = voice ? voice[0] : period ? 0.5 + 0.5 * Math.sin((t / period) * Math.PI * 2) : state === 'offline' ? 0 : 0.5;
  const color = COLOR[state];
  ctx.clearRect(0, 0, px, px);
  ctx.save();
  if (voice) voiceRing(ctx, r, voice);
  else {
    ctx.beginPath();
    ctx.arc(r, r, r * 0.78, 0, Math.PI * 2);
  }
  ctx.lineWidth = r * (voice ? 0.05 : 0.12);
  ctx.strokeStyle = color;
  ctx.shadowColor = color;
  ctx.shadowBlur = r * (0.35 + 0.35 * breathe);
  ctx.globalAlpha = 0.65 + 0.35 * breathe;
  ctx.stroke();
  ctx.restore();

  // sphere: dark body with the reference body's off-centre sheen
  const orbR = r * 0.62;
  const body = ctx.createRadialGradient(r - orbR * 0.23, r - orbR * 0.35, orbR * 0.07, r, r, orbR);
  body.addColorStop(0, '#141c24');
  body.addColorStop(1, '#05070a');
  ctx.beginPath();
  ctx.arc(r, r, orbR, 0, Math.PI * 2);
  ctx.fillStyle = body;
  ctx.fill();
  ctx.save();
  ctx.clip();
  const sheen = ctx.createRadialGradient(r - orbR * 0.3, r - orbR * 0.4, 0, r - orbR * 0.3, r - orbR * 0.4, orbR * 0.8);
  sheen.addColorStop(0, 'rgba(120,170,200,0.26)');
  sheen.addColorStop(1, 'rgba(120,170,200,0)');
  ctx.fillStyle = sheen;
  ctx.fillRect(0, 0, px, px);
  ctx.restore();

  // face: geometry from the reference body, 31 units to the orb radius
  const s = orbR / 31;
  const detail = orbR >= DETAIL_MIN_R;
  const thick = detail ? 1 : 1.5; // a few device pixels across: thicken so it still reads
  const lid = state === 'offline' ? 0.3 : voice ? 0.85 + 0.15 * breathe : 0.55 + 0.45 * breathe;
  // the assistant panel's face looks up while it thinks, and back at the person to speak
  const up = voice && state === 'thinking' ? 4 * s : 0;
  const blink = blinkScale(t);
  for (const side of [-1, 1]) {
    const ex = r + side * 11.5 * s;
    const ey = r - s - up;
    ctx.globalAlpha = 1;
    if (detail) {
      ctx.globalAlpha = 0.1;
      ellipse(ctx, ex, ey, 7.5 * s, 5.5 * s * blink, color);
    }
    ctx.globalAlpha = lid;
    ellipse(ctx, ex, ey, 6 * s * thick, 4 * s * thick * blink, color);
  }
  ctx.globalAlpha = 1;
  drawMouth(ctx, state, color, r, s, t, thick, voice?.[0]);
}

interface AvatarOrbProps {
  size: keyof typeof SIZE;
}

/**
 * The assistant's face: a dark sphere with glowing eyes and a mouth inside a
 * state-coloured glowing ring: CSS for the halo, one canvas for the rest. Clicking it opens the cockpit.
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
    let timer: ReturnType<typeof setTimeout> | undefined;
    const start = performance.now();
    // A timer between draws, not a frame request on every refresh: the screen can rest in between.
    // The frame request after it holds the draw while the page is hidden.
    const tick = (now: number) => {
      const t = Math.max(0, now - start);
      drawOrb(canvas, state, t);
      const wait = nextFrameIn(state, t);
      if (wait !== null) timer = setTimeout(() => { frame = requestAnimationFrame(tick); }, wait);
    };
    tick(start);
    return () => {
      clearTimeout(timer);
      cancelAnimationFrame(frame);
    };
  }, [state, px]);

  return (
    <button
      data-avatar
      data-avatar-size={size}
      type="button"
      onClick={() => navigate('/cockpit')}
      title={`${LABEL[state]} — open the cockpit`}
      className="flex flex-col items-center justify-center gap-1 shrink-0 cursor-pointer"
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
      <span data-avatar-label className={size !== 'large' ? 'sr-only' : 'text-xs'}>
        {LABEL[state]}
      </span>
    </button>
  );
}
