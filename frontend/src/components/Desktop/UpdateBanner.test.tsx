import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { UpdateBanner } from './UpdateChecker';

const noop = () => {};
const show = (state: Parameters<typeof UpdateBanner>[0]['state']) =>
  renderToStaticMarkup(
    <UpdateBanner state={state} version="1.0.9" progress={40} errorMsg="" showDisable={false}
      onDownload={noop} onRelaunch={noop} onLater={noop} onDisable={noop} />,
  );

describe('UpdateBanner', () => {
  it('says it is a new update and what to click', () => {
    const html = show('available');
    expect(html).toContain('New update 1.0.9 available');
    expect(html).toContain('click Download to install');
  });
  it('names the downloading and restart states', () => {
    expect(show('downloading')).toContain('Downloading update…');
    expect(show('ready')).toContain('Restart to finish the update');
  });
});
