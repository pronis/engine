// Reads an answer aloud while it is still being written. The first sentence goes out alone so the
// voice starts early; each later request takes everything written meanwhile, since a guest's box
// counts every request against a daily cap and a pause per sentence sounds broken.
import { synthesizeSpeech } from '../lib/api';
import { toSpeakableText } from '../lib/message-text';
import { loudness } from './hearing';

/** One request stays under this: a longer one takes longer to make than the speech before it lasts. */
const MAX_CHARS = 700;
/** The next stretch is asked for this long before the one playing ends, or once the answer is whole. */
const LEAD_S = 4;
const SENTENCES = new Intl.Segmenter(undefined, { granularity: 'sentence' });

/** The next stretch of `text` from `from` that is ready to be said: whole sentences, never into a
 * code block still open. Null while there is none; `done` takes what is left. */
export function nextStretch(text: string, from: number, first: boolean, done: boolean): { say: string; to: number } | null {
  const rest = text.slice(from);
  const ends: number[] = [];
  for (const { index: to } of SENTENCES.segment(rest)) { // the last one may still be growing, so only starts count
    const open = (rest.slice(0, to).match(/```/g)?.length ?? 0) % 2 === 1;
    if (!open && rest.slice(0, to).trim()) ends.push(to);
  }
  if (done) ends.push(rest.length);
  // "1." or "Dr." alone is no first sentence.
  const fits = first ? ends.find((to) => rest.slice(0, to).trim().length >= 12) : ends.filter((to) => to <= MAX_CHARS).pop();
  const to = fits ?? (first ? (done ? rest.length : undefined) : ends[0]);
  if (!to || !rest.slice(0, to).trim()) return null;
  return { say: rest.slice(0, to), to: from + to };
}

export interface SpeakerEvents {
  /** sound starts */
  started: () => void;
  /** everything was said, or nothing could be; `error` says why */
  ended: (error?: string) => void;
}

export class Speaker {
  private text = '';
  private at = 0;
  private done = false;
  private first = true;
  private ended = false;
  private making: AbortController | null = null;
  private waiting: AudioBuffer | null = null;
  private playing: AudioBufferSourceNode | null = null;
  private endsAt = 0;
  private later: ReturnType<typeof setTimeout> | undefined;
  private ctx = new AudioContext();
  private analyser = this.ctx.createAnalyser();
  private buf: Float32Array<ArrayBuffer>;

  constructor(private on: SpeakerEvents) {
    this.analyser.fftSize = 1024;
    this.buf = new Float32Array(this.analyser.fftSize);
    this.analyser.connect(this.ctx.destination);
  }

  /** The answer so far. One that got shorter started over (a tool ran): what it says next is new. */
  feed(text: string, done: boolean): void {
    if (this.ended) return;
    if (text.length < this.at) this.at = 0;
    this.text = text;
    this.done = done;
    this.pump();
  }

  level(): number {
    return this.playing ? loudness(this.analyser, this.buf) : 0;
  }

  stop(): void {
    if (this.ended) return;
    this.ended = true;
    clearTimeout(this.later);
    this.making?.abort();
    if (this.playing) {
      this.playing.onended = null;
      this.playing.stop();
      this.playing = null;
    }
    void this.ctx.close();
  }

  private finish(error?: string): void {
    this.stop();
    this.on.ended(error);
  }

  private pump(): void {
    if (this.ended || this.making || this.waiting) return;
    clearTimeout(this.later);
    const spare = this.playing && !this.done ? this.endsAt - this.ctx.currentTime - LEAD_S : 0;
    if (spare > 0) {
      this.later = setTimeout(() => this.pump(), spare * 1000);
      return;
    }
    const next = nextStretch(this.text, this.at, this.first, this.done);
    if (!next) {
      if (this.done && !this.playing) this.finish();
      return;
    }
    this.at = next.to;
    const say = toSpeakableText(next.say);
    if (!say) return this.pump();
    this.first = false;
    void this.make(say);
  }

  private async make(say: string): Promise<void> {
    const mine = (this.making = new AbortController());
    try {
      const blob = await synthesizeSpeech(say, { signal: mine.signal });
      const sound = await this.ctx.decodeAudioData(await blob.arrayBuffer());
      if (this.ended) return;
      this.making = null;
      this.waiting = sound;
      this.play();
    } catch (err) {
      if (this.ended) return;
      this.making = null;
      const why = err instanceof Error ? err.message : 'no sound came back';
      // What already plays is heard to its end.
      if (this.playing) this.playing.onended = () => this.finish(why);
      else this.finish(why);
    }
  }

  private play(): void {
    if (this.playing || !this.waiting) return;
    const node = this.ctx.createBufferSource();
    node.buffer = this.waiting;
    this.waiting = null;
    node.connect(this.analyser);
    node.onended = () => {
      this.playing = null;
      this.play();
      this.pump();
    };
    this.playing = node;
    void this.ctx.resume();
    node.start();
    this.endsAt = this.ctx.currentTime + (node.buffer?.duration ?? 0);
    this.on.started();
    this.pump();
  }
}
