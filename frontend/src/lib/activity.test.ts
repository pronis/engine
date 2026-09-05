import { describe, expect, it } from 'vitest';
import { ACTIVITY_CAP, appendActivity, reduceActivity, toActivityRow, truncate } from './activity';
import type { ActivityInput, ActivityRow } from './activity';
import type { ToolCallInfo } from '../types';

const agent = (type: string, timestamp: number, data: Record<string, unknown>): ActivityInput => ({
  source: 'agent',
  event: { type, timestamp, data },
});

describe('activity normalizer', () => {
  it('turns a fixed sequence of all three shapes into the expected rows', () => {
    const call: ToolCallInfo = { id: 'sse1', tool: 'web_search', arguments: '{"q":"weather"}', status: 'running' };
    const rows = reduceActivity([
      agent('agent_tick_start', 1700000000, { agent_id: 'a1', agent_name: 'Scout' }),
      agent('tool_call_start', 1700000001, { agent: 'a1', tool: 'read_file', arguments: { path: 'notes.md' } }),
      { source: 'log', entry: { timestamp: 1700000001500, level: 'info', category: 'chat', message: 'Request: "hi" → qwen' }, id: 'log-1' },
      agent('tool_call_end', 1700000002, { agent: 'a1', tool: 'read_file', success: true, result: '# notes', latency: 0.3 }),
      { source: 'tool', call },
      { source: 'tool', call: { ...call, status: 'success', result: 'sunny' } },
      agent('agent_tick_end', 1700000003, { agent_id: 'a1', duration: 3.0 }),
    ]);

    expect(rows.map((r) => [r.id, r.kind, r.label, r.detail, r.status])).toEqual([
      ['run:a1:1700000000000', 'run', 'Scout', 'Run finished in 3.0s', 'success'],
      ['tool:a1:read_file:1700000001000', 'tool', 'read_file', '{"path":"notes.md"} → # notes', 'success'],
      ['log-1', 'chat', 'chat', 'Request: "hi" → qwen', 'info'],
      ['tool:sse1', 'tool', 'web_search', '{"q":"weather"} → sunny', 'success'],
    ]);
    // Event-bus seconds become browser milliseconds; a row keeps the ts it first appeared with.
    expect(rows[0].ts).toBe(1700000000000);
    expect(rows[1].ts).toBe(1700000001000);
  });

  it('the same tool-call id twice is one row, amended from arguments to result', () => {
    const start: ToolCallInfo = { id: 'tc-9', tool: 'calc', arguments: '{"expr":"2+2"}', status: 'running' };
    const one = reduceActivity([{ source: 'tool', call: start }]);
    expect(one).toHaveLength(1);
    expect(one[0]).toMatchObject({ id: 'tool:tc-9', status: 'running', detail: '{"expr":"2+2"}' });

    const two = reduceActivity([{ source: 'tool', call: { ...start, status: 'error', result: 'division by zero' } }], one);
    expect(two).toHaveLength(1);
    expect(two[0]).toMatchObject({ id: 'tool:tc-9', status: 'error', detail: '{"expr":"2+2"} → division by zero', ts: one[0].ts });
  });

  it('an agent tool end lands on the latest still-running start of that tool, not an older finished one', () => {
    const rows = reduceActivity([
      agent('tool_call_start', 10, { agent: 'a1', tool: 'shell' }),
      agent('tool_call_end', 11, { agent: 'a1', tool: 'shell', success: true, result: 'ok' }),
      agent('tool_call_start', 12, { agent: 'a1', tool: 'shell' }),
      agent('tool_call_end', 13, { agent: 'a1', tool: 'shell', success: false, result: 'exit 1' }),
    ]);
    expect(rows.map((r) => r.status)).toEqual(['success', 'error']);
    expect(rows[1].detail).toBe('exit 1');
  });

  it('a run error amends the run row and an end with no start still shows', () => {
    const rows = reduceActivity([
      agent('agent_tick_start', 1, { agent_id: 'a2', agent_name: 'Filer' }),
      agent('agent_tick_error', 2, { agent_id: 'a2', error: 'budget exhausted' }),
      agent('tool_call_end', 3, { agent: 'a2', tool: 'ghost', success: true }),
    ]);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({ label: 'Filer', status: 'error', detail: 'Run failed: budget exhausted' });
    expect(rows[1]).toMatchObject({ label: 'ghost', status: 'success' });
  });

  it('log levels and categories map to status and kind', () => {
    const row = toActivityRow({ source: 'log', entry: { timestamp: 5, level: 'error', category: 'model', message: 'Failed to load x' } });
    expect(row).toMatchObject({ kind: 'model', status: 'error', detail: 'Failed to load x', ts: 5 });
  });

  it('caps the buffer at 300 by dropping the oldest', () => {
    let rows: ActivityRow[] = [];
    for (let i = 0; i < ACTIVITY_CAP + 5; i++) {
      rows = appendActivity(rows, { id: `r${i}`, kind: 'chat', label: 'chat', detail: '', ts: i, status: 'info' });
    }
    expect(rows).toHaveLength(ACTIVITY_CAP);
    expect(rows[0].id).toBe('r5');
    expect(rows[rows.length - 1].id).toBe(`r${ACTIVITY_CAP + 4}`);
  });

  it('truncates long detail to one line', () => {
    expect(truncate('a\n\nb   c')).toBe('a b c');
    expect(truncate('x'.repeat(500))).toHaveLength(240);
  });
});
