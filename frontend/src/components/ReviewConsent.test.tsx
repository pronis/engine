import { renderToStaticMarkup } from 'react-dom/server';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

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

async function load() {
  vi.resetModules();
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} });
  const mod = await import('./ReviewConsent');
  const { useAppStore } = await import('../lib/store');
  return { ...mod, useAppStore };
}

describe('review consent popup and setting', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('shows the French text in full and preselects Share', async () => {
    const { ReviewConsentDialog } = await load();
    const answers: boolean[] = [];
    const el = ReviewConsentDialog({ lang: 'fr', owner: 'Sam', onAnswer: (s) => answers.push(s), onClose: () => {} }) as ReactElement;
    const html = renderToStaticMarkup(el);
    expect(html).toContain('Aider à améliorer cet assistant ?');
    expect(html).toContain("l&#x27;ordinateur de Sam");
    expect(html).toContain('Une limite honnête');
    expect(html).toContain('Partager pour aider');
    expect(html).toContain('Ne pas partager');
    const share = find(el, (e) => e.type === 'button' && e.props.autoFocus);
    expect(share.props.children).toBe('Partager pour aider');
    share.props.onClick();
    find(el, (e) => e.type === 'button' && e.props.children === 'Ne pas partager').props.onClick();
    expect(answers).toEqual([true, false]);
  });

  it('English popup has Share preselected', async () => {
    const { ReviewConsentDialog } = await load();
    const el = ReviewConsentDialog({ lang: 'en', owner: '', onAnswer: () => {}, onClose: () => {} }) as ReactElement;
    expect(find(el, (e) => e.type === 'button' && e.props.autoFocus).props.children).toBe('Share to help');
    expect(renderToStaticMarkup(el)).toContain("Don&#x27;t share");
  });

  it('closing without choosing leaves the setting unanswered', async () => {
    const { ReviewConsentDialog, useAppStore } = await load();
    const onClose = vi.fn();
    const el = ReviewConsentDialog({ lang: 'en', owner: '', onAnswer: () => {}, onClose }) as ReactElement;
    (el as any).props.onKeyDown({ key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
    expect(useAppStore.getState().settings.shareReviews).toBe('unset');
  });

  it('the Settings toggle shows the full text and flips the stored state at once', async () => {
    const { ReviewsSetting, useAppStore } = await load();
    const { toggleShareReviews } = await import('../lib/reviews');
    const render = () =>
      ReviewsSetting({ lang: 'fr', owner: 'Sam', on: useAppStore.getState().settings.shareReviews === 'on', onToggle: toggleShareReviews }) as ReactElement;
    const html = renderToStaticMarkup(render());
    expect(html).toContain('Une limite honnête');
    expect(html).toContain('aria-checked="false"');
    find(render(), (e) => e.props?.role === 'switch').props.onClick();
    expect(useAppStore.getState().settings.shareReviews).toBe('on');
    expect(renderToStaticMarkup(render())).toContain('aria-checked="true"');
    find(render(), (e) => e.props?.role === 'switch').props.onClick();
    expect(useAppStore.getState().settings.shareReviews).toBe('off');
  });
});
