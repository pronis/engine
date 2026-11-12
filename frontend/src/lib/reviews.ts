import { doorOf } from './androidUpdate';
import { isTauri } from './api';
import { remoteGuestMode } from './guest';
import type { Lang } from './guestGuide';
import { splitComposed } from './attachments';
import { stripThinkTags } from './message-text';
import type { Conversation } from '../types';

/**
 * Anonymous feedback: in a guest build, the guest can send one whole chat to the owner's door,
 * on purpose and after a confirmation. The door knows the caller only through Tailscale;
 * nothing here sends a login, a user id or a device id.
 */
const TURN_MAX = 32000;
const TURNS_MAX = 400;
const SHORT_MAX = 200;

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

/** The turns the door takes: typed text and answers, never attached documents or think tags. */
function turnsOf(conversation: Conversation): { role: 'user' | 'assistant'; content: string }[] {
  const turns: { role: 'user' | 'assistant'; content: string }[] = [];
  for (const m of conversation.messages) {
    if (m.queued) continue;
    const text = m.role === 'user' ? splitComposed(m.content).typed : stripThinkTags(m.content);
    if (text) turns.push({ role: m.role, content: text.slice(0, TURN_MAX) });
  }
  return turns.slice(-TURNS_MAX);
}

/** The share button shows in a guest build, on a chat that already has an answer. */
export function shareChatShown(door: string | null, conversation: Conversation | undefined): boolean {
  return !!door && !!conversation?.messages.some((m) => m.role === 'assistant' && !m.queued && !!stripThinkTags(m.content));
}

/** An explicit act, not a setting: sends the whole chat to the owner's door. */
export async function shareChat(conversation: Conversation): Promise<'sent' | 'limited' | 'failed'> {
  try {
    const door = await reviewDoor();
    if (!door) return 'failed';
    const res = await fetch(`${door}/reviews`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        conversation: turnsOf(conversation),
        model: (conversation.model ?? '').slice(0, SHORT_MAX),
        app_version: (import.meta.env.VITE_APP_VERSION ?? '').slice(0, SHORT_MAX),
      }),
    });
    if (res.status === 429) return 'limited';
    return res.status === 204 || res.ok ? 'sent' : 'failed';
  } catch {
    return 'failed';
  }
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

export interface ReviewText {
  title: string;
  body: string;
  label: string;
  send: string;
  cancel: string;
  sent: string;
  limited: string;
  unreachable: string;
}

const EN = {
  title: 'Share this chat with {owner}?',
  body: "This whole chat, every question you typed and every answer, is sent to {owner}'s laptop as feedback, with the model's name, the app version and the hour (not the minute). Attached documents are not sent, only what you typed and the answers. {owner} cannot see who sent it: nothing names you or your account, and everyone's feedback is mixed together. It is not used to train any AI, is never sent to a company or cloud service, and is deleted automatically 24 hours after it arrives. One honest limit: if the chat names you or someone you know, or you are the only person using the assistant that hour, {owner} could guess it was you.",
  label: 'Share this chat',
  send: 'Send this chat',
  cancel: 'Cancel',
  sent: 'Sent to {owner}.',
  limited: 'Too much sent this hour; try again later.',
  unreachable: "Could not reach {owner}'s laptop.",
  owner: 'the owner',
};

const FR = {
  title: 'Partager cette conversation avec {owner} ?',
  body: "Toute cette conversation, chaque question que vous avez écrite et chaque réponse, est envoyée sur l'ordinateur de {owner} comme retour d'expérience, avec le nom du modèle, la version de l'application et l'heure (sans les minutes). Les documents joints ne sont pas envoyés, seulement ce que vous avez écrit et les réponses. {owner} ne peut pas voir qui l'a envoyée : rien ne vous nomme, ni vous ni votre compte, et les retours de tout le monde sont mélangés. Elle ne sert à entraîner aucune IA, n'est jamais envoyée à une entreprise ni à un service cloud, et est effacée automatiquement 24 heures après son arrivée. Une limite honnête : si la conversation vous nomme ou nomme quelqu'un que vous connaissez, ou si vous êtes seul à utiliser l'assistant pendant cette heure-là, {owner} pourrait deviner que c'était vous.",
  label: 'Partager cette conversation',
  send: 'Envoyer cette conversation',
  cancel: 'Annuler',
  sent: 'Envoyé à {owner}.',
  limited: "Trop d'envois cette heure-ci ; réessayez plus tard.",
  unreachable: "Impossible de joindre l'ordinateur de {owner}.",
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
    title: fill(t.title),
    body: fill(t.body),
    label: t.label,
    send: t.send,
    cancel: t.cancel,
    sent: fill(t.sent),
    limited: t.limited,
    unreachable: fill(t.unreachable),
  };
}
