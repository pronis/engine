import { toast } from 'sonner';
import { notifyAllowed, notifyWhenAway, previewText, requestNotify } from './answer-notify';
import type { Lang } from './guestGuide';

/** What a person waits for when an answer takes more than a moment. */
export type WaitKind = 'turn' | 'image' | 'video' | 'research';

const TOAST_ID = 'wait-notice';
const CONFIRM_MS = 6000;
/** At the top: it stays while the answer is made, and must not cover the message box and its Stop. */
const PLACE = { id: TOAST_ID, position: 'top-center' } as const;
const BUTTON = { height: 36, padding: '0 14px', borderRadius: 8, background: 'var(--color-accent)', color: 'var(--color-on-accent)' };

const COPY: Record<Lang, {
  waiting: Record<WaitKind, string>;
  ready: Record<WaitKind, string>;
  failed: Record<WaitKind, string>;
  offer: string;
  promise: string;
  action: string;
  open: string;
}> = {
  en: {
    waiting: {
      turn: 'You’re in line for the model',
      image: 'Your picture is on its way',
      video: 'Your video takes a few minutes',
      research: 'Your research takes a few minutes',
    },
    ready: {
      turn: 'Your answer is ready',
      image: 'Your picture is ready',
      video: 'Your video is ready',
      research: 'Your research is ready',
    },
    failed: {
      turn: 'Your answer did not come through',
      image: 'Your picture could not be made',
      video: 'Your video could not be made',
      research: 'Your research stopped',
    },
    offer: 'Get a notification when it’s ready, and do something else meanwhile.',
    promise: 'You’ll get a notification when it’s ready. Keep the app open in the background.',
    action: 'Notify me',
    open: 'Open the chat to see why.',
  },
  fr: {
    waiting: {
      turn: 'Vous êtes dans la file d’attente',
      image: 'Votre image arrive',
      video: 'Votre vidéo prend quelques minutes',
      research: 'Votre recherche prend quelques minutes',
    },
    ready: {
      turn: 'Votre réponse est prête',
      image: 'Votre image est prête',
      video: 'Votre vidéo est prête',
      research: 'Votre recherche est prête',
    },
    failed: {
      turn: 'Votre réponse n’est pas arrivée',
      image: 'Votre image n’a pas pu être créée',
      video: 'Votre vidéo n’a pas pu être créée',
      research: 'Votre recherche s’est arrêtée',
    },
    offer: 'Recevez une notification quand c’est prêt, et faites autre chose en attendant.',
    promise: 'Vous recevrez une notification quand c’est prêt. Gardez l’application ouverte en arrière-plan.',
    action: 'Me prévenir',
    open: 'Ouvrez la discussion pour voir pourquoi.',
  },
};

/** The wait a tool call means, or null for a quick one. */
export function toolWait(tool: string): WaitKind | null {
  if (tool === 'image_generate') return 'image';
  if (tool === 'video_generate') return 'video';
  return tool === 'research' ? 'research' : null;
}

/** One answer's wait: `start` at its first long part, `end` once it is there, failed or stopped. */
export function waitNotice(lang: Lang) {
  let kind: WaitKind | null = null;
  let over = false;
  const c = COPY[lang];
  const promise = (k: WaitKind) =>
    toast(c.waiting[k], { ...PLACE, description: c.promise, duration: CONFIRM_MS, action: undefined });
  return {
    async start(next: WaitKind): Promise<void> {
      const first = kind === null;
      kind = next; // the last long part names what is ready
      if (!first) return;
      const allowed = await notifyAllowed();
      if (over || allowed === 'denied') return;
      if (allowed === 'granted') {
        promise(next);
        return;
      }
      toast(c.waiting[next], {
        ...PLACE,
        description: c.offer,
        actionButtonStyle: BUTTON,
        duration: Infinity,
        action: {
          label: c.action,
          onClick: (e) => {
            e.preventDefault(); // stays until the browser's own question is answered
            void requestNotify().then((ok) => {
              if (ok && !over) promise(kind ?? next);
              else toast.dismiss(TOAST_ID);
            });
          },
        },
      });
    },
    /** True when this answer was waited for, and so said its own notification. */
    end(outcome: 'ready' | 'failed' | 'stopped', answer: string): boolean {
      over = true;
      if (kind === null) return false;
      toast.dismiss(TOAST_ID);
      if (outcome === 'ready') void notifyWhenAway(c.ready[kind], previewText(answer) || c.ready[kind]);
      if (outcome === 'failed') void notifyWhenAway(c.failed[kind], c.open);
      return true;
    },
  };
}
