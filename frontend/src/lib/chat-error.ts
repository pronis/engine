import { savedLang, type Lang } from './guestGuide';
import { webBuild } from './guest';
import { isTauri } from './api';

/** A chat request the door refused, or an error frame it sent mid-stream. */
export class ChatError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly detail: string,
  ) {
    super(`Chat request failed: ${status}`);
  }
}

/** The door answers `{"error": {"message", "type", "code"}}`; anything else yields an empty code. */
export function chatErrorFromBody(status: number, body: unknown): ChatError {
  const e = (body as { error?: { message?: unknown; code?: unknown; type?: unknown } } | null)?.error;
  const text = (v: unknown) => (typeof v === 'string' ? v : '');
  return new ChatError(status, text(e?.code) || text(e?.type), text(e?.message));
}

export async function chatErrorFromResponse(res: Response): Promise<ChatError> {
  return chatErrorFromBody(res.status, await res.json().catch(() => null));
}

/** The `api` source detail when the engine answers 503: its process is up, the door behind it is not. Read verbatim by the ribbon and notifications. */
export const MODEL_DOWN = 'model unreachable';

/**
 * The app's own server cannot be reached, so a message can wait for it: the `api` source sees it
 * come back. That includes the engine's `unreachable` (a desktop engine up, the door behind it down):
 * its /health answers 503 then, which the `api` source polls. Not this: a refusal, which keeps its
 * worded error, and `box_unreachable`, a model box behind a running door.
 */
export function isOffline(err: unknown): boolean {
  if (err instanceof TypeError) return true;
  if (err instanceof ChatError && err.code === 'unreachable') return true;
  // Tailscale serve in front of a stopped door answers an HTML 502 with no error body
  return err instanceof ChatError && err.status === 502 && err.code === '';
}

export const OFFLINE_NOTE: Record<Lang, string> = {
  en: 'The assistant is offline. Messages you send are kept on this device and sent when it is back.',
  fr: 'L’assistant est hors ligne. Les messages que vous envoyez sont gardés sur cet appareil et envoyés à son retour.',
};

/** A guest's note while the owner's computer does not answer: Tailscale off on this device and the
 * box off both read as a failed fetch, so it names the one the guest can fix first. */
export function waitingOwnerNote(lang: Lang, owner: string, web: boolean = webBuild()): string {
  const who = owner.trim();
  if (web) {
    return lang === 'fr'
      ? `En attente de l’ordinateur de ${who || 'l’hôte'}. Il est peut-être éteint ou en train de redémarrer. Les messages que vous envoyez restent sur cet appareil et partent quand il répond.`
      : `Waiting for ${who ? `${who}’s` : 'the owner’s'} computer. It may be off or restarting. Messages you send stay on this device and go out when it answers.`;
  }
  return lang === 'fr'
    ? `En attente de l’ordinateur de ${who || 'l’hôte'}. Vérifiez que Tailscale est activé sur cet appareil (sauf si vous êtes connecté par le site web) ; sinon il est peut-être éteint ou en train de redémarrer. Les messages que vous envoyez restent sur cet appareil et partent quand il répond.`
    : `Waiting for ${who ? `${who}’s` : 'the owner’s'} computer. Check that Tailscale is on on this device (unless you signed in on the website); otherwise it may be off or restarting. Messages you send stay on this device and go out when it answers.`;
}

export const WAITING_MARK: Record<Lang, string> = {
  en: 'Waiting to send',
  fr: 'En attente d’envoi',
};

type Text = Record<Lang, string>;

const TRY_AGAIN: Text = {
  en: 'The assistant is not reachable right now (the owner’s computer may be restarting). Try again in a minute.',
  fr: 'L’assistant est injoignable pour le moment (l’ordinateur de l’hôte redémarre peut-être). Réessayez dans une minute.',
};
/** The desktop app answers from its own engine, which stops with the app or takes a moment to start. */
const OWN_ENGINE: Text = {
  en: 'The app’s own engine stopped or is still starting. Wait a moment and try again.',
  fr: 'Le moteur de l’application s’est arrêté ou démarre encore. Patientez un instant et réessayez.',
};
export const INTERRUPTED_NOTE: Text = {
  en: 'Stopped when the app closed.',
  fr: 'Arrêtée à la fermeture de l’application.',
};
/**
 * What an unreachable server does to a send. Nothing came back at all: the message never arrived and
 * waits to be sent when the server answers. The server had begun answering (any event) and then went
 * away, as when the desktop app closes with its own engine: the person runs it again, never us.
 */
export function unreachableOutcome(heard: boolean, hadOutput: boolean): 'interrupt' | 'queue' | 'error' {
  if (heard) return 'interrupt';
  return hadOutput ? 'error' : 'queue';
}
export const RUN_AGAIN: Text = { en: 'Run again', fr: 'Relancer' };
const GENERIC = (status: number): Text => ({
  en: `The assistant could not answer (error ${status}). Try again.`,
  fr: `L\u2019assistant n\u2019a pas pu r\u00e9pondre (erreur ${status}). R\u00e9essayez.`,
});
export const BY_CODE: Record<string, Text> = {
  model_not_shared: {
    en: 'The model is not available right now. Try again in a minute.',
    fr: 'Le modèle n’est pas disponible pour le moment. Réessayez dans une minute.',
  },
  model_not_found: {
    en: 'The model is not available right now. Try again in a minute.',
    fr: 'Le modèle n’est pas disponible pour le moment. Réessayez dans une minute.',
  },
  owner_priority: {
    en: 'The owner is using the model. Try again in a minute.',
    fr: 'L’hôte utilise le modèle. Réessayez dans une minute.',
  },
  owner_busy: {
    en: 'The owner is using the model. Try again in a minute.',
    fr: 'L’hôte utilise le modèle. Réessayez dans une minute.',
  },
  queue_timeout: {
    en: 'The model stayed busy too long. Try again in a few minutes.',
    fr: 'Le modèle est resté occupé trop longtemps. Réessayez dans quelques minutes.',
  },
  daily_cap: {
    en: 'Your daily limit is reached. It comes back tomorrow.',
    fr: 'Votre limite quotidienne est atteinte. Elle revient demain.',
  },
  rate_limited: {
    en: 'Too many requests. Wait a moment and try again.',
    fr: 'Trop de requêtes. Patientez un instant et réessayez.',
  },
  busy: {
    en: 'Too many requests. Wait a moment and try again.',
    fr: 'Trop de requêtes. Patientez un instant et réessayez.',
  },
  unauthenticated: {
    en: 'You are signed out. Sign in again (Tailscale, or your friend’s website) and retry.',
    fr: 'Vous êtes déconnecté. Reconnectez-vous (Tailscale, ou le site de votre ami) puis réessayez.',
  },
  not_a_guest: {
    en: 'This account is not on the owner’s guest list.',
    fr: 'Ce compte n’est pas sur la liste des invités de l’hôte.',
  },
  box_locked: {
    en: 'The model box is starting up or locked. Try again in a minute.',
    fr: 'Le boîtier du modèle démarre ou est verrouillé. Réessayez dans une minute.',
  },
  box_busy: {
    en: 'The model is busy with another request. Try again in a minute.',
    fr: 'Le modèle traite une autre demande. Réessayez dans une minute.',
  },
  box_unreachable: TRY_AGAIN,
  unreachable: TRY_AGAIN,
  box_load_timeout: {
    en: 'The model took too long to load. Try again in a minute.',
    fr: 'Le modèle a mis trop de temps à se charger. Réessayez dans une minute.',
  },
  gpu_timeout: {
    en: 'The model took too long to answer. Try again with a shorter message.',
    fr: 'Le modèle a mis trop de temps à répondre. Réessayez avec un message plus court.',
  },
  too_large: {
    en: 'This conversation is too long for the model. Start a new chat or send less text.',
    fr: 'Cette conversation est trop longue pour le modèle. Commencez une nouvelle conversation ou envoyez moins de texte.',
  },
  budget_exhausted: {
    en: 'The owner’s budget for this model is used up. Try again later.',
    fr: 'Le budget de l’hôte pour ce modèle est épuisé. Réessayez plus tard.',
  },
  no_vision: {
    en: 'This model can’t see pictures. Ask the owner to lend a model that reads images.',
    fr: 'Ce modèle ne voit pas les images. Demandez à l’hôte de prêter un modèle qui lit les images.',
  },
  sharing_off: {
    en: 'The owner is not sharing the assistant right now. Try again later.',
    fr: 'L’hôte ne partage pas l’assistant pour le moment. Réessayez plus tard.',
  },
};
BY_CODE.box_key = BY_CODE.model_not_shared;

/** The website signs guests in with Google, so its sign-in and refusal texts say that, never Tailscale. */
const WEB_BY_CODE: Record<string, Text> = {
  unauthenticated: {
    en: 'Your sign-in has expired. Reload the page to sign in again with Google, then retry.',
    fr: 'Votre connexion a expiré. Rechargez la page pour vous reconnecter avec Google, puis réessayez.',
  },
  not_a_guest: {
    en: 'This Google address is not on the owner’s guest list. Send the host the Google address you signed in with.',
    fr: 'Cette adresse Google n’est pas sur la liste des invités de l’hôte. Envoyez à l’hôte l’adresse Google avec laquelle vous vous êtes connecté.',
  },
};
const WEB_BY_STATUS: Record<number, string> = { 401: 'unauthenticated', 403: 'not_a_guest' };

const BY_STATUS: Record<number, Text> = {
  401: BY_CODE.unauthenticated,
  403: BY_CODE.not_a_guest,
  429: BY_CODE.rate_limited,
  503: BY_CODE.owner_priority,
  502: TRY_AGAIN,
  504: TRY_AGAIN,
};

/**
 * The text a guest reads for a failed chat. A code the door sends gets our own wording in the
 * guest's language (the door's messages are English-only); an unknown code shows the door's
 * message when it is plain text; else the status decides. A fetch TypeError means the door is
 * restarting or unreachable. The raw detail stays out of the message (the log keeps it).
 */
export function describeChatError(
  err: unknown,
  lang: Lang = savedLang(),
  web: boolean = webBuild(),
  desktop: boolean = isTauri(),
): string {
  if (err instanceof ChatError) {
    if (web) {
      const own = (o: object) => Object.prototype.hasOwnProperty.call(o, err.code);
      const key = own(WEB_BY_CODE) ? err.code : own(BY_CODE) ? undefined : WEB_BY_STATUS[err.status];
      if (key && WEB_BY_CODE[key]) return WEB_BY_CODE[key][lang];
    }
    const known = BY_CODE[err.code] ?? (err.code ? undefined : BY_STATUS[err.status]);
    if (known) return known[lang];
    const msg = err.detail.trim();
    // The door's own wording is written for the apps, which reach it over Tailscale.
    if (msg && msg.length <= 200 && !msg.includes('<') && !(web && /tailscale|tailnet|ts\.net/i.test(msg))) return msg;
    return (BY_STATUS[err.status] ?? GENERIC(err.status))[lang];
  }
  if (err instanceof TypeError) return (desktop ? OWN_ENGINE : TRY_AGAIN)[lang];
  return err instanceof Error ? err.message : String(err);
}
