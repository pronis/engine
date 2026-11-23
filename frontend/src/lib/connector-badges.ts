import { GOOGLE_SIGN_IN_SOURCES } from './guest';

export type Maturity = 'tested' | 'beta';

/** Verified end to end on a live account (2026-11-23); every other connector is complete code not yet run live. */
const TESTED: readonly string[] = ['imap', 'upload', 'hackernews'];

/** Connectors that need the user's own developer app, whatever the engine carries. */
const OWN_APP: readonly string[] = ['slack', 'notion', 'spotify', 'strava', 'dropbox'];

export function maturityOf(id: string): Maturity {
  return TESTED.includes(id) ? 'tested' : 'beta';
}

/** `hasGoogleClient`: the engine carries a Google app, so Google cards need none of the user's. The Gmail card defaults to an app password, which needs no app either. */
export function needsOwnApp(id: string, hasGoogleClient: boolean): boolean {
  if (OWN_APP.includes(id)) return true;
  return !hasGoogleClient && id !== 'gmail_imap' && GOOGLE_SIGN_IN_SOURCES.includes(id);
}

export function badgesFor(id: string, hasGoogleClient: boolean): string[] {
  const labels = [maturityOf(id) === 'tested' ? 'Tested' : 'Beta'];
  if (needsOwnApp(id, hasGoogleClient)) labels.push('Needs your own app');
  return labels;
}
