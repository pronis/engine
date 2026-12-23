import { doorOf } from './androidUpdate';
import { doorAuth, engineUrl } from './door';
import { isTauri } from './api';
import { remoteGuestMode } from './guest';
import type { Lang } from './guestGuide';
import { splitComposed } from './attachments';
import { stripThinkTags } from './message-text';
import type { ChatMessage, Conversation } from '../types';

/**
 * Anonymous feedback: in a guest build, the guest can send one whole chat to the owner's door,
 * on purpose and after a confirmation. The door knows the caller only through Tailscale;
 * nothing here sends a login, a user id or a device id.
 */
const TURN_MAX = 32000;
const TURNS_MAX = 400;
const SHORT_MAX = 200;
export const NOTE_MAX = 2000;

/** The build's door, or null when this is not a guest build (the feature is then absent). */
export async function reviewDoor(): Promise<string | null> {
  if (import.meta.env.VITE_REMOTE_AGENT) {
    const url = engineUrl();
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

/** The turns the door takes: typed text and answers, never attached documents or think tags. `ids` holds each turn's message id. */
function turnsOf(conversation: Conversation): { turns: { role: 'user' | 'assistant'; content: string }[]; ids: string[] } {
  const turns: { role: 'user' | 'assistant'; content: string }[] = [];
  const ids: string[] = [];
  for (const m of conversation.messages) {
    if (m.queued) continue;
    const text = m.role === 'user' ? splitComposed(m.content).typed : stripThinkTags(m.content);
    if (!text) continue;
    turns.push({ role: m.role, content: text.slice(0, TURN_MAX) });
    ids.push(m.id);
  }
  return { turns: turns.slice(-TURNS_MAX), ids: ids.slice(-TURNS_MAX) };
}

/** The report button shows under a finished answer, in a guest build (a door). */
export function reportShown(door: string | null, message: ChatMessage, isLive: boolean): boolean {
  return !!door && !isLive && message.role === 'assistant' && !message.queued && !!stripThinkTags(message.content);
}

/** An explicit act, not a setting: sends the whole chat, a note and the marked answer's index to the owner's door. */
export async function shareChat(
  conversation: Conversation,
  note = '',
  flaggedId?: string,
): Promise<'sent' | 'limited' | 'failed'> {
  try {
    const door = await reviewDoor();
    if (!door) return 'failed';
    const { turns, ids } = turnsOf(conversation);
    const flagged = flaggedId === undefined ? -1 : ids.indexOf(flaggedId);
    const res = await fetch(`${door}/reviews`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(await doorAuth(`${door}/reviews`)) },
      body: JSON.stringify({
        conversation: turns,
        model: (conversation.model ?? '').slice(0, SHORT_MAX),
        app_version: (import.meta.env.VITE_APP_VERSION ?? '').slice(0, SHORT_MAX),
        note: note.trim().slice(0, NOTE_MAX),
        ...(flagged >= 0 ? { flagged } : {}),
      }),
    });
    if (res.status === 429) return 'limited';
    return res.status === 204 || res.ok ? 'sent' : 'failed';
  } catch {
    return 'failed';
  }
}

const OWNER_KEY = 'hai-owner-name';

/** The owner's first name from the door; the last one seen while the door is down; empty if never. */
export async function fetchOwner(door: string): Promise<string> {
  const stored = (): string => {
    try {
      return localStorage.getItem(OWNER_KEY) ?? '';
    } catch {
      return '';
    }
  };
  try {
    const res = await fetch(`${door}/reviews/owner`, { headers: await doorAuth(`${door}/reviews/owner`) });
    if (!res.ok) return stored();
    const data = await res.json();
    const name = typeof data?.owner === 'string' ? data.owner.trim() : '';
    if (!name) return stored();
    try {
      localStorage.setItem(OWNER_KEY, name);
    } catch {
      // storage blocked: the name just is not remembered
    }
    return name;
  } catch {
    return stored();
  }
}

export interface ReviewText {
  title: string;
  body: string;
  label: string;
  noteLabel: string;
  send: string;
  cancel: string;
  sent: string;
  limited: string;
  unreachable: string;
}

const EN = {
  title: 'Report this answer to {owner}',
  body: "This is a problem report. The whole chat, every question you typed and every answer, is sent to {owner}'s laptop so {owner} can follow what went wrong. It goes with your note, the model's name, the app version and the hour (not the minute). Attached documents are not sent, only what you typed and the answers. {owner} cannot see who sent it: nothing names you or your account, and everyone's feedback is mixed together. It is not used to train any AI, is never sent to a company or cloud service, and is deleted automatically 72 hours after it arrives. One honest limit: if the chat names you or someone you know, or you are the only person using the assistant that hour, {owner} could guess it was you.",
  label: 'Report a problem with this answer',
  noteLabel: 'What went wrong? (optional)',
  send: 'Send report',
  cancel: 'Cancel',
  sent: 'Sent to {owner}.',
  limited: 'Too much sent this hour; try again later.',
  unreachable: "Could not reach {owner}'s laptop.",
  owner: 'the owner',
};

const FR = {
  title: 'Signaler cette réponse à {owner}',
  body: "C'est un signalement de problème. Toute cette conversation, chaque question que vous avez écrite et chaque réponse, est envoyée sur l'ordinateur de {owner} pour que {owner} puisse suivre ce qui n'a pas marché. Elle part avec votre note, le nom du modèle, la version de l'application et l'heure (sans les minutes). Les documents joints ne sont pas envoyés, seulement ce que vous avez écrit et les réponses. {owner} ne peut pas voir qui l'a envoyée : rien ne vous nomme, ni vous ni votre compte, et les retours de tout le monde sont mélangés. Elle ne sert à entraîner aucune IA, n'est jamais envoyée à une entreprise ni à un service cloud, et est effacée automatiquement 72 heures après son arrivée. Une limite honnête : si la conversation vous nomme ou nomme quelqu'un que vous connaissez, ou si vous êtes seul à utiliser l'assistant pendant cette heure-là, {owner} pourrait deviner que c'était vous.",
  label: 'Signaler un problème avec cette réponse',
  noteLabel: "Qu'est-ce qui n'a pas marché ? (facultatif)",
  send: 'Envoyer le signalement',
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
    label: fill(t.label),
    noteLabel: t.noteLabel,
    send: t.send,
    cancel: t.cancel,
    sent: fill(t.sent),
    limited: t.limited,
    unreachable: fill(t.unreachable),
  };
}
