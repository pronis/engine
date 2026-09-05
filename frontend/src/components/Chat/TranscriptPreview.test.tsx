import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';
import type { SourceStatus } from '../../lib/sources';
import { TranscriptPreview, formatElapsed } from './TranscriptPreview';

const ok: SourceStatus = { id: 'speech', label: 'Speech backend', state: 'ok', since: 0 };
const offline: SourceStatus = { ...ok, state: 'offline', detail: 'unreachable', since: Date.now() - 65000, fix: '/settings' };

const render = (props: Partial<React.ComponentProps<typeof TranscriptPreview>>) =>
  renderToStaticMarkup(
    <MemoryRouter>
      <TranscriptPreview state="idle" elapsedMs={0} level={0} interim="" error={null} source={ok} {...props} />
    </MemoryRouter>,
  );

describe('TranscriptPreview', () => {
  it('idle with the backend ok mounts nothing — never an empty container', () => {
    expect(render({})).toBe('');
  });

  it('recording: level dots, the elapsed counter and the listening hint', () => {
    const html = render({ state: 'recording', elapsedMs: 7300, level: 0.6 });
    expect(html).toContain('data-transcript-preview="recording"');
    expect(html).toContain('data-level-dots');
    expect(html).toContain('>0:07<');
    expect(html).toContain('Listening…');
    expect(html).not.toContain('data-transcript-error');
  });

  it('recording with a partial channel shows the interim text instead of the hint', () => {
    const html = render({ state: 'recording', elapsedMs: 1000, level: 0.2, interim: 'hello wor' });
    expect(html).toContain('hello wor');
    expect(html).not.toContain('Listening…');
  });

  it('transcribing: the spinner and the counter, no dots', () => {
    const html = render({ state: 'transcribing', elapsedMs: 61000 });
    expect(html).toContain('data-transcript-preview="transcribing"');
    expect(html).toContain('Transcribing…');
    expect(html).toContain('>1:01<');
    expect(html).not.toContain('data-level-dots');
  });

  it('error: the message verbatim, whatever the recorder state', () => {
    const html = render({ error: 'Microphone permission denied' });
    expect(html).toContain('data-transcript-preview="error"');
    expect(html).toContain('Microphone permission denied');
    expect(html).not.toContain('data-elapsed');
  });

  it('a transcription error wins over the offline chip, so a failed one-shot is never silent', () => {
    const html = render({ error: 'Transcription failed: HTTP 503', source: offline });
    expect(html).toContain('data-transcript-preview="error"');
    expect(html).toContain('Transcription failed: HTTP 503');
  });

  it('offline backend, idle: the source chip with its detail and fix — distinct from absent', () => {
    const html = render({ source: offline });
    expect(html).toContain('data-transcript-preview="offline"');
    expect(html).toContain('data-source-chip="speech"');
    expect(html).toContain('data-state="offline"');
    expect(html).toContain('unreachable');
    expect(html).not.toContain('not configured');
  });

  it('formatElapsed pads seconds and rolls minutes', () => {
    expect(formatElapsed(0)).toBe('0:00');
    expect(formatElapsed(59999)).toBe('0:59');
    expect(formatElapsed(125000)).toBe('2:05');
  });
});
