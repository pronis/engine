import { doorOf } from './androidUpdate';
import { isTauri } from './api';
import { remoteGuestMode } from './guest';
import { pickLang, type Lang } from './guestGuide';
import { splitComposed } from './attachments';
import { stripThinkTags } from './message-text';
import { useAppStore } from './store';

/**
 * Anonymous reviews: in a guest build, with the guest's consent, each completed
 * answer goes to the owner's door. The door knows the caller only through
 * Tailscale; nothing here sends a login, a user id or a device id.
 */
export type ShareReviews = 'unset' | 'on' | 'off';

const QUESTION_MAX = 32000;
const SHORT_MAX = 200;
const LANG_KEY = 'guest-guide-lang';

/** The build's door, or null when this is not a guest build (the feature is then absent). */
export async function reviewDoor(): Promise<string | null> {
  if (import.meta.env.VITE_REMOTE_AGENT) {
    const url = import.meta.env.VITE_API_URL ?? '';
    return remoteGuestMode(import.meta.env) && url ? doorOf(url) : null;
  }
  if (!isTauri()) return null;
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    const door = await invoke<string | null>('guest_door');
    return door || null;
  } catch {
    return null;
  }
}

function postReview(door: string, question: string, answer: string, model: string): Promise<Response> {
  return fetch(`${door}/reviews`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question: question.slice(0, QUESTION_MAX),
      answer: stripThinkTags(answer).slice(0, QUESTION_MAX),
      model: model.slice(0, SHORT_MAX),
      app_version: (import.meta.env.VITE_APP_VERSION ?? '').slice(0, SHORT_MAX),
    }),
  });
}

/** Fire and forget: a failure is dropped, never queued, retried or shown. */
export async function shareReview(question: string, answer: string, model: string): Promise<void> {
  try {
    if (useAppStore.getState().settings.shareReviews !== 'on') return;
    const door = await reviewDoor();
    // the guest may have switched it off while the door was being resolved
    if (!door || useAppStore.getState().settings.shareReviews !== 'on') return;
    await postReview(door, question, answer, model);
  } catch {
    // a review is a courtesy; never break the chat turn over it
  }
}

/**
 * An explicit act, not the setting: sends every question/answer pair already stored on this
 * device, oldest first, one at a time. Stops at the first 429 (the door's hourly limit).
 * shortcut: pairs already shared live are sent again, track sent ids if owners see duplicates
 */
export async function shareHistory(): Promise<{ sent: number; failed: number; stopped: boolean }> {
  const result = { sent: 0, failed: 0, stopped: false };
  const door = await reviewDoor();
  if (!door) return result;
  const pairs: { question: string; answer: string; model: string; at: number }[] = [];
  try {
    const store = JSON.parse(localStorage.getItem('openjarvis-conversations') ?? '{}');
    for (const conv of Object.values<any>(store?.conversations ?? {})) {
      const msgs: any[] = Array.isArray(conv?.messages) ? conv.messages : [];
      msgs.forEach((a, i) => {
        const q = msgs[i - 1];
        if (a?.role !== 'assistant' || q?.role !== 'user' || typeof a.content !== 'string' || !a.content) return;
        pairs.push({
          question: splitComposed(String(q.content ?? '')).typed,
          answer: a.content,
          model: String(a.model ?? conv.model ?? ''),
          at: typeof a.timestamp === 'number' ? a.timestamp : 0,
        });
      });
    }
  } catch {
    return result;
  }
  pairs.sort((x, y) => x.at - y.at);
  for (const p of pairs) {
    try {
      const res = await postReview(door, p.question, p.answer, p.model);
      if (res.status === 429) {
        result.stopped = true;
        break;
      }
      if (res.ok) result.sent++;
      else result.failed++;
    } catch {
      result.failed++;
    }
  }
  return result;
}

export function setShareReviews(value: 'on' | 'off'): void {
  useAppStore.getState().updateSettings({ shareReviews: value });
}

export function toggleShareReviews(): void {
  setShareReviews(useAppStore.getState().settings.shareReviews === 'on' ? 'off' : 'on');
}

/** The owner's first name from the door; empty on any failure. */
export async function fetchOwner(door: string): Promise<string> {
  try {
    const res = await fetch(`${door}/reviews/owner`);
    if (!res.ok) return '';
    const data = await res.json();
    return typeof data?.owner === 'string' ? data.owner.trim() : '';
  } catch {
    return '';
  }
}

export function reviewLang(): Lang {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(LANG_KEY);
  } catch {
    // storage can be blocked; the browser language decides
  }
  return pickLang(saved, typeof navigator === 'undefined' ? undefined : navigator.language);
}

export interface ReviewText {
  title: string;
  body: string;
  share: string;
  decline: string;
  recent: string;
  sendNow: string;
  sendNowHelp: string;
  sent: (n: number) => string;
  unreachable: string;
  nothing: string;
  stopped: string;
}

const EN = {
  title: 'Help improve this assistant?',
  body: "If you agree, each question you type here and the assistant's answer are sent to {owner}'s laptop, with the model's name, the app version and the hour (not the minute). {owner} reads them to find bugs and see how the system could work better, and cannot see who asked: nothing sent names you or your account, and everyone's questions are mixed together. The idea: when something does not work well, you tell {owner}, who can then see what happened and fix it; that is also why everything is deleted after 24 hours. Earlier conversations you choose to send are kept the same way: 24 hours, then deleted. They are not used to train any AI and are not sent to any company or cloud service. They stay on {owner}'s laptop and are deleted automatically 24 hours after they arrive. Documents you attach are not sent, only what you type and the answer. You can stop at any time in Settings, and it takes effect at once. One honest limit: if a question names you or someone you know, or if you are the only person using the assistant in that hour, {owner} could guess it was you.",
  share: 'Share to help',
  decline: "Don't share",
  recent: 'Also send my earlier questions and answers (everything already in this app)',
  sendNow: 'Send my earlier conversations now',
  sendNowHelp: 'Useful when something did not work well: {owner} can see what happened and fix it.',
  sent: (n: number) => `Sent ${n}.`,
  unreachable: "Could not reach {owner}'s laptop.",
  nothing: 'Nothing to send.',
  stopped: 'The rest can be sent in an hour.',
  owner: 'the owner',
};

const FR = {
  title: 'Aider à améliorer cet assistant ?',
  body: "Si vous acceptez, chaque question que vous écrivez ici et la réponse de l'assistant sont envoyées sur l'ordinateur de {owner}, avec le nom du modèle, la version de l'application et l'heure (sans les minutes). {owner} les lit pour trouver les bugs et voir comment le système pourrait mieux fonctionner, sans pouvoir savoir qui a demandé quoi : rien de ce qui est envoyé ne vous nomme, ni vous ni votre compte, et les questions de tout le monde sont mélangées. L'idée : quand quelque chose ne marche pas bien, vous le dites à {owner}, qui peut alors voir ce qui s'est passé et le corriger ; c'est aussi pour cela que tout est effacé après 24 heures. Les conversations précédentes que vous choisissez d'envoyer suivent la même règle : 24 heures, puis effacées. Elles ne servent à entraîner aucune IA et ne sont envoyées à aucune entreprise ni à aucun service cloud. Elles restent sur l'ordinateur de {owner} et sont effacées automatiquement 24 heures après leur arrivée. Les documents que vous joignez ne sont pas envoyés, seulement ce que vous écrivez et la réponse. Vous pouvez arrêter à tout moment dans les Réglages, avec effet immédiat. Une limite honnête : si une question vous nomme ou nomme quelqu'un que vous connaissez, ou si vous êtes seul à utiliser l'assistant pendant cette heure-là, {owner} pourrait deviner que c'était vous.",
  share: 'Partager pour aider',
  decline: 'Ne pas partager',
  recent: "Envoyer aussi mes questions et réponses précédentes (tout ce qui est déjà dans l'application)",
  sendNow: 'Envoyer mes conversations précédentes maintenant',
  sendNowHelp: "Utile quand quelque chose n'a pas bien marché : {owner} peut voir ce qui s'est passé et le corriger.",
  sent: (n: number) => `${n} envoyé(s).`,
  unreachable: "Impossible de joindre l'ordinateur de {owner}.",
  nothing: 'Rien à envoyer.',
  stopped: 'Le reste pourra être envoyé dans une heure.',
  owner: 'le propriétaire',
};

export function reviewText(lang: Lang, owner: string): ReviewText {
  const t = lang === 'fr' ? FR : EN;
  const name = owner.trim();
  const fill = (text: string) => {
    let out = text.split('{owner}').join(name || t.owner);
    if (!name) {
      // the fallback is a phrase, not a name: it needs its article's grammar
      out = out.split('de le propriétaire').join('du propriétaire').split('à le propriétaire').join('au propriétaire');
      out = out.replace(/(^|\. )(the owner|le propriétaire)/g, (_m: string, a: string, b: string) => a + b[0].toUpperCase() + b.slice(1));
    }
    return out;
  };
  return {
    title: t.title,
    body: fill(t.body),
    share: t.share,
    decline: t.decline,
    recent: t.recent,
    sendNow: t.sendNow,
    sendNowHelp: fill(t.sendNowHelp),
    sent: t.sent,
    unreachable: fill(t.unreachable),
    nothing: t.nothing,
    stopped: t.stopped,
  };
}
