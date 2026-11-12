import { describe, expect, it } from 'vitest';
import { answerAfter } from './sse';

describe('answerAfter', () => {
  it('keeps only the text after the last tool call, as the engine keeps the last turn', () => {
    // A phone chat (2026-11-11) read "Let me search ... Those are skill pages ..." before its answer.
    const events: [string | undefined, string?][] = [
      [undefined, 'Let me search the pages.'],
      ['tool_call_start'],
      ['tool_call_end'],
      [undefined, 'Those are skill pages. Let me search more specifically:'],
      ['tool_call_start'],
      ['tool_call_progress'],
      ['tool_call_end'],
      [undefined, 'Memory has '],
      [undefined, 'five stores.'],
    ];
    expect(events.reduce((text, [event, content]) => answerAfter(text, event, content), '')).toBe(
      'Memory has five stores.',
    );
  });

  it('keeps an answer that called no tool whole', () => {
    expect(answerAfter(answerAfter('', undefined, 'Hello '), 'message', 'there')).toBe('Hello there');
  });
});
