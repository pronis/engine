import type { ConnectorInfo } from '../types/connectors';
import { GOOGLE_SIGN_IN_SOURCES } from './guest';

export type EssentialId = 'mail' | 'calendar' | 'files';

export interface Essential {
  id: EssentialId;
  label: string;
  /** The Data Sources card that connects it without a Google sign-in. */
  connectorId: string;
  connected: boolean;
}

const MAIL = ['imap', 'gmail_imap', 'gmail'];

/** The engine carries a Google app, so one sign-in is enough and no one needs a Cloud project. */
export function googleClientAvailable(list: Pick<ConnectorInfo, 'connector_id' | 'oauth_setup'>[]): boolean {
  return list.some((c) => GOOGLE_SIGN_IN_SOURCES.includes(c.connector_id) && c.oauth_setup?.has_credentials === true);
}

/** The Data Sources link that opens a card. */
export const connectLink = (id: string) => `/data-sources?connect=${encodeURIComponent(id)}`;

/** The card `?connect=<id>` opens: the unified Gmail card is `gmail_imap`. */
export const cardForConnectParam = (id: string) => (id === 'gmail' ? 'gmail_imap' : id);

/**
 * What a new chat offers. `cards` is empty once all three are connected. `googleSignIn`
 * lists the Google connectors one sign-in covers (the first starts the flow), or null.
 */
export function essentialsFor(list: ConnectorInfo[]): { cards: Essential[]; googleSignIn: string[] | null } {
  const on = (id: string) => list.some((c) => c.connector_id === id && c.connected);
  const cards: Essential[] = [
    { id: 'mail', label: 'Mail', connectorId: 'imap', connected: MAIL.some(on) },
    { id: 'calendar', label: 'Calendar', connectorId: 'gcalendar', connected: on('gcalendar') },
    { id: 'files', label: 'Files', connectorId: 'gdrive', connected: on('gdrive') },
  ];
  if (cards.every((c) => c.connected)) return { cards: [], googleSignIn: null };
  const covered = [
    !cards[1].connected && 'gcalendar',
    !cards[2].connected && 'gdrive',
    !cards[0].connected && 'gmail',
  ].filter((id): id is string => !!id);
  return { cards, googleSignIn: googleClientAvailable(list) && covered.length ? covered : null };
}
