import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ResearchTimeline } from './ResearchTimeline';

describe('ResearchTimeline steps', () => {
  it('lists each streamed step under the search, unquoted, and counts only the search', () => {
    // A Deep Research on the door showed nothing for minutes (2026-11-11).
    const html = renderToStaticMarkup(
      <ResearchTimeline
        isLive
        hasContent={false}
        traces={[
          { id: 'a', query: 'best VPS paid in monero', status: 'pending' },
          { id: 'b', query: 'Reading https://a.example/vps', status: 'complete', step: true },
        ]}
      />,
    );
    expect(html).toContain('Search 1');
    expect(html).toContain('“best VPS paid in monero”');
    expect(html).toContain('Step');
    expect(html).toContain('Reading https://a.example/vps');
    expect(html).not.toContain('“Reading');
    expect(html).toContain('1 search');
    expect(html).not.toContain('2 searches');
  });
});
