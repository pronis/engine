import { describe, expect, it } from 'vitest';
import type { ConnectorInfo } from '../types/connectors';
import { cardForConnectParam, connectLink, essentialsFor, googleClientAvailable } from './essentials';

const info = (id: string, connected = false, client?: boolean): ConnectorInfo => ({
  connector_id: id,
  display_name: id,
  auth_type: 'oauth',
  connected,
  oauth_setup: client === undefined ? null : { provider: 'Google', setup_url: '', setup_hint: '', has_credentials: client },
});

const base = (client: boolean, on: string[] = []) =>
  ['imap', 'gmail_imap', 'gmail', 'gcalendar', 'gdrive'].map((id) =>
    info(id, on.includes(id), id.startsWith('g') && id !== 'gmail_imap' ? client : undefined),
  );

describe('essentialsFor', () => {
  it('without a Google client sends each card to its Data Sources card', () => {
    const r = essentialsFor(base(false));
    expect(r.cards.map((c) => [c.id, c.connected, c.connectorId])).toEqual([
      ['mail', false, 'imap'],
      ['calendar', false, 'gcalendar'],
      ['files', false, 'gdrive'],
    ]);
    expect(r.googleSignIn).toBeNull();
  });

  it('with a Google client offers one sign-in covering calendar, files and mail', () => {
    expect(essentialsFor(base(true)).googleSignIn).toEqual(['gcalendar', 'gdrive', 'gmail']);
  });

  it('counts mail connected through imap alone and leaves Gmail out of the sign-in', () => {
    const r = essentialsFor(base(true, ['imap']));
    expect(r.cards[0].connected).toBe(true);
    expect(r.googleSignIn).toEqual(['gcalendar', 'gdrive']);
  });

  it('counts gmail_imap and gmail as mail too', () => {
    expect(essentialsFor(base(false, ['gmail_imap'])).cards[0].connected).toBe(true);
    expect(essentialsFor(base(false, ['gmail'])).cards[0].connected).toBe(true);
  });

  it('shows nothing once all three are connected', () => {
    const r = essentialsFor(base(true, ['imap', 'gcalendar', 'gdrive']));
    expect(r.cards).toEqual([]);
    expect(r.googleSignIn).toBeNull();
  });

  it('shows no sign-in when only mail is missing and no client exists', () => {
    const r = essentialsFor(base(false, ['gcalendar', 'gdrive']));
    expect(r.cards).toHaveLength(3);
    expect(r.googleSignIn).toBeNull();
  });
});

describe('googleClientAvailable', () => {
  it('is true only when a Google entry reports has_credentials', () => {
    expect(googleClientAvailable(base(true))).toBe(true);
    expect(googleClientAvailable(base(false))).toBe(false);
    expect(googleClientAvailable([])).toBe(false);
  });
});

describe('deep link', () => {
  it('round-trips an id through ?connect= and maps gmail to the unified card', () => {
    expect(connectLink('gcalendar')).toBe('/data-sources?connect=gcalendar');
    expect(cardForConnectParam('gmail')).toBe('gmail_imap');
    expect(cardForConnectParam('imap')).toBe('imap');
  });
});
