import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ToolCallCard } from './ToolCallCard';

const steps = ['Searching the web: Atomium', 'Reading https://en.wikipedia.org/wiki/Atomium'];

describe('ToolCallCard steps', () => {
  it('shows what a running tool is doing now in place of its arguments', () => {
    const html = renderToStaticMarkup(
      <ToolCallCard
        toolCall={{ id: '1', tool: 'research', arguments: '{"question":"Atomium"}', status: 'running', steps }}
      />,
    );
    expect(html).toContain('Reading https://en.wikipedia.org/wiki/Atomium');
    expect(html).not.toContain('Searching the web: Atomium');
  });

  it('goes back to its arguments once the tool is done', () => {
    const html = renderToStaticMarkup(
      <ToolCallCard
        toolCall={{ id: '1', tool: 'research', arguments: '{"question":"Atomium"}', status: 'success', steps }}
      />,
    );
    expect(html).toContain('Atomium');
    expect(html).not.toContain('Reading https://');
  });
});
