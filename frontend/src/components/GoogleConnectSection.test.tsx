import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { GoogleConnectView, type GoogleConnectState } from './GoogleConnectSection';

const base: GoogleConnectState = { available: true, connected: false, busy: false, error: '' };
const view = (s: Partial<GoogleConnectState>) => renderToStaticMarkup(<GoogleConnectView state={{ ...base, ...s }} onConnect={() => {}} />);

describe('Connect Google on the website', () => {
  it('offers one button while Google is not connected', () => {
    const html = view({});
    expect(html).toContain('>Connect Google<');
    expect(html).toContain('Gmail, Drive, Calendar and Contacts');
  });

  it('says it is connected and offers no button once it is', () => {
    const html = view({ connected: true });
    expect(html).toContain('Google is connected');
    expect(html).not.toContain('<button');
  });

  it('shows nothing when the site has no Google client', () => {
    expect(view({ available: false })).toBe('');
  });

  it('waits on Google, then says why a sign-in failed', () => {
    expect(view({ busy: true })).toContain('disabled=""');
    expect(view({ error: 'Authorization timed out — please try again.' })).toContain('role="alert"');
  });
});
