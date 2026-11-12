import { renderToStaticMarkup } from 'react-dom/server';
import type { ReactElement } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { ShareChatDialog } from './ReviewConsent';

function find(node: any, pred: (el: any) => boolean): any {
  if (!node || typeof node !== 'object') return null;
  if (Array.isArray(node)) {
    for (const n of node) {
      const f = find(n, pred);
      if (f) return f;
    }
    return null;
  }
  if (pred(node)) return node;
  return find(node.props?.children, pred);
}

const draw = (lang: 'en' | 'fr', owner: string, onConfirm = () => {}, onCancel = () => {}) =>
  ShareChatDialog({ lang, owner, onConfirm, onCancel }) as ReactElement;

describe('share chat dialog', () => {
  it('shows the English text with the owner name', () => {
    const html = renderToStaticMarkup(draw('en', 'Sam'));
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain('Share this chat with Sam?');
    expect(html).toContain('sent to Sam&#x27;s laptop');
    expect(html).toContain('Attached documents are not sent');
    expect(html).toContain('deleted automatically 24 hours');
    expect(html).toContain('One honest limit');
    expect(html).toContain('Send this chat');
    expect(html).toContain('Cancel');
  });

  it('shows the French text with the owner name', () => {
    const html = renderToStaticMarkup(draw('fr', 'Sam'));
    expect(html).toContain('Partager cette conversation avec Sam ?');
    expect(html).toContain('l&#x27;ordinateur de Sam');
    expect(html).toContain('Une limite honnête');
    expect(html).toContain('Envoyer cette conversation');
    expect(html).toContain('Annuler');
  });

  it('falls back to the owner phrase', () => {
    expect(renderToStaticMarkup(draw('fr', ''))).toContain('l&#x27;ordinateur du propriétaire');
    expect(renderToStaticMarkup(draw('en', ''))).toContain('the owner&#x27;s laptop');
  });

  it('Cancel, Escape and the backdrop cancel and send nothing; confirm confirms', () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const el = draw('en', '', onConfirm, onCancel);
    find(el, (e) => e.type === 'button' && e.props.children === 'Cancel').props.onClick();
    (el as any).props.onKeyDown({ key: 'Escape' });
    (el as any).props.onClick({ target: 1, currentTarget: 1 });
    expect(onCancel).toHaveBeenCalledTimes(3);
    expect(onConfirm).not.toHaveBeenCalled();
    find(el, (e) => e.type === 'button' && e.props.children === 'Send this chat').props.onClick();
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
