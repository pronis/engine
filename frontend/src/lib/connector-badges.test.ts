import { describe, expect, it } from 'vitest';
import { SOURCE_CATALOG } from '../types/connectors';
import { badgesFor, maturityOf } from './connector-badges';

describe('connector badges', () => {
  it('gives every catalog id exactly one maturity', () => {
    expect(SOURCE_CATALOG.length).toBeGreaterThan(5);
    for (const { connector_id: id } of SOURCE_CATALOG) {
      expect(['tested', 'beta'], id).toContain(maturityOf(id));
    }
  });

  it('marks only the live-verified connectors as tested', () => {
    expect(SOURCE_CATALOG.filter((c) => maturityOf(c.connector_id) === 'tested').map((c) => c.connector_id).sort()).toEqual(['imap', 'upload']);
    expect(maturityOf('hackernews')).toBe('tested');
    expect(maturityOf('gdrive')).toBe('beta');
  });

  it('adds "Needs your own app" for developer-app connectors, and Google ones only without an engine client', () => {
    expect(badgesFor('slack', false)).toEqual(['Beta', 'Needs your own app']);
    expect(badgesFor('dropbox', true)).toEqual(['Beta', 'Needs your own app']);
    expect(badgesFor('gdrive', false)).toEqual(['Beta', 'Needs your own app']);
    expect(badgesFor('gdrive', true)).toEqual(['Beta']);
    expect(badgesFor('gmail_imap', false)).toEqual(['Beta']);
    expect(badgesFor('imap', false)).toEqual(['Tested']);
  });
});
