import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  McpServersView,
  initialMcpState,
  mcpReducer,
  suggestName,
  type McpState,
} from './McpServersSection';
import { addMcpServer, discoverMcpTools, fetchMcpServers, removeMcpServer } from '../lib/api';

const TOOLS = [
  { name: 'read_inbox', description: 'Read mail' },
  { name: 'send_email', description: 'Send mail' },
];

function stubFetch(handler: (url: string, init: RequestInit) => unknown, status = 200) {
  const fn = vi.fn(async (url: string, init: RequestInit = {}) => ({
    ok: status < 400,
    status,
    json: async () => handler(url, init),
  }));
  vi.stubGlobal('fetch', fn);
  vi.stubGlobal('localStorage', { getItem: () => null });
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

describe('connected services api', () => {
  it('lists servers', async () => {
    const fn = stubFetch(() => ({ servers: [{ name: 'g', url: 'https://x', include_tools: ['a'], token_set: true }] }));
    expect((await fetchMcpServers())[0].name).toBe('g');
    expect(fn.mock.calls[0]![0]).toContain('/v1/mcp/servers');
  });

  it('check sends the address and key, and returns the tools', async () => {
    const fn = stubFetch(() => ({ tools: TOOLS }));
    expect(await discoverMcpTools('https://x/mcp', 'k')).toEqual(TOOLS);
    const [url, init] = fn.mock.calls[0]!;
    expect(url).toContain('/v1/mcp/servers/discover');
    expect(JSON.parse(init!.body as string)).toEqual({ url: 'https://x/mcp', token: 'k' });
  });

  it('save sends only the ticked names', async () => {
    const fn = stubFetch(() => ({ name: 'g', live: true, gated_out: [] }));
    await addMcpServer({ name: 'g', url: 'https://x/mcp', include_tools: ['read_inbox'] });
    const body = JSON.parse(fn.mock.calls[0]![1]!.body as string);
    expect(body).toEqual({ name: 'g', url: 'https://x/mcp', include_tools: ['read_inbox'] });
  });

  it('remove deletes by encoded name', async () => {
    const fn = stubFetch(() => ({ removed: true }));
    await removeMcpServer('g');
    expect(fn.mock.calls[0]![0]).toContain('/v1/mcp/servers/g');
    expect(fn.mock.calls[0]![1]!.method).toBe('DELETE');
  });

  it('turns a route error into its plain-words text', async () => {
    stubFetch(() => ({ detail: 'The service does not offer: nope' }), 422);
    await expect(addMcpServer({ name: 'g', url: 'https://x', include_tools: ['nope'] }))
      .rejects.toThrow('The service does not offer: nope');
  });
});

describe('connected services screen', () => {
  it('a check leaves every tool unticked; ticking and re-checking behave', () => {
    let s = mcpReducer(initialMcpState, { type: 'checked', tools: TOOLS });
    expect(s.ticked).toEqual([]);
    s = mcpReducer(s, { type: 'toggle', tool: 'send_email' });
    expect(s.ticked).toEqual(['send_email']);
    s = mcpReducer(s, { type: 'toggle', tool: 'send_email' });
    expect(s.ticked).toEqual([]);
    s = mcpReducer(mcpReducer(s, { type: 'toggle', tool: 'read_inbox' }), { type: 'field', field: 'url', value: 'https://y' });
    expect(s.tools).toBeNull(); // a new address drops the stale check
    expect(s.ticked).toEqual([]);
  });

  const noop = vi.fn();
  const view = (state: McpState) =>
    renderToStaticMarkup(
      <McpServersView state={state} dispatch={noop} onCheck={noop} onSave={noop} onRemove={noop} />,
    );

  it('shows found tools as unticked checkboxes, and Connect disabled until one is ticked', () => {
    const html = view({ ...initialMcpState, url: 'https://x', name: 'g', tools: TOOLS });
    expect(html).toContain('read_inbox');
    expect(html).toContain('send_email');
    expect(html.match(/type="checkbox"/g)).toHaveLength(2);
    expect(html).not.toContain('checked=""');
    expect(html.match(/<button[^>]*disabled[^>]*>Connect/)).not.toBeNull();
  });

  it('lists connected servers with a Remove button and a confirm step', () => {
    const servers = [{ name: 'gmail', url: 'https://x/mcp', include_tools: ['read_inbox'], token_set: true }];
    const html = view({ ...initialMcpState, servers });
    expect(html).toContain('gmail');
    expect(html).toContain('Allowed: read_inbox');
    expect(html).toContain('Remove');
    expect(html).not.toContain('Yes, remove');
    expect(view({ ...initialMcpState, servers, confirmRemove: 'gmail' })).toContain('Yes, remove');
  });

  it('shows a route error as text', () => {
    expect(view({ ...initialMcpState, error: 'The service does not offer: nope' })).toContain('does not offer: nope');
  });

  it('suggests a name from the address', () => {
    expect(suggestName('https://mail.example.com/mcp')).toBe('mail-example-com');
    expect(suggestName('nonsense')).toBe('');
  });
});
