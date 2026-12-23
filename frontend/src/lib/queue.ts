import { doorAuth } from './door';
import type { Lang } from './guestGuide';
import type { QueueInfo } from '../types';

/** What the door says about the shared model's line, before a message is sent. */
export interface QueueBusy {
  busy: boolean;
  owner_requests: number;
  friend_answered: boolean;
  friends_waiting: number;
}

/** The door's `GET /queue` for a model, or null on any failure (the busy line then stays hidden). */
export async function fetchQueue(door: string, model: string): Promise<QueueBusy | null> {
  try {
    const res = await fetch(`${door}/queue?model=${encodeURIComponent(model)}`, { headers: await doorAuth(door) });
    if (!res.ok) return null;
    const d = await res.json();
    if (typeof d?.busy !== 'boolean') return null;
    return {
      busy: d.busy,
      owner_requests: Number(d.owner_requests) || 0,
      friend_answered: !!d.friend_answered,
      friends_waiting: Number(d.friends_waiting) || 0,
    };
  } catch {
    return null;
  }
}

const who = (owner: string, lang: Lang) => owner || (lang === 'fr' ? 'L’hôte' : 'The owner');

/** The reason line of a wait, from the door's detail; empty when an older door gave none. */
export function queueReason(q: QueueInfo, owner: string, lang: Lang): string {
  const fr = lang === 'fr';
  if (q.owner_requests) return fr ? `${who(owner, lang)} utilise le modèle` : `${who(owner, lang)} is using the model`;
  if (q.friend_answered) return fr ? 'Réponse à un autre ami en cours' : 'Answering another friend';
  const n = q.friends_ahead ?? 0;
  if (n > 0) return fr ? `${n} ami${n > 1 ? 's' : ''} avant vous` : `${n} friend${n > 1 ? 's' : ''} before you`;
  return '';
}

export function queueTitle(ahead: number, lang: Lang): string {
  if (ahead <= 0) return lang === 'fr' ? 'Vous êtes le prochain' : 'You’re next';
  return lang === 'fr' ? `En file d’attente — ${ahead} devant vous` : `In line — ${ahead} ahead of you`;
}

/** The one calm line above the message box, or '' when the model is free. */
export function busyLine(b: QueueBusy | null, owner: string, lang: Lang): string {
  if (!b?.busy) return '';
  const fr = lang === 'fr';
  if (b.owner_requests > 0)
    return fr
      ? `${who(owner, lang)} utilise le modèle en ce moment — votre message attendra son tour`
      : `${who(owner, lang)} is using the model right now — your message will wait in line`;
  const n = b.friends_waiting;
  if (n > 0) return fr ? `${n} ami${n > 1 ? 's' : ''} en attente` : `${n} friend${n > 1 ? 's' : ''} waiting`;
  return fr
    ? 'Le modèle répond à un autre ami — votre message attendra son tour'
    : 'The model is answering another friend — your message will wait in line';
}
