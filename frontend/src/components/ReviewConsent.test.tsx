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

const DOOR = 'https://door.example.ts.net:18710';

/** useState without a renderer: the components are called as functions, so state lives in slots. */
let slots: unknown[] = [];
let cursor = 0;
const render = <T,>(fn: () => T): T => {
  cursor = 0;
  return fn();
};

const HISTORY = {
  version: 1,
  activeId: null,
  conversations: {
    c: {
      id: 'c', model: 'm', messages: [
        { id: '1', role: 'user', content: 'q', timestamp: 1 },
        { id: '2', role: 'assistant', content: 'a', timestamp: 2 },
      ],
    },
  },
};

async function load(fetchImpl: () => Promise<unknown> = async () => ({ ok: true, status: 204 })) {
  vi.resetModules();
  slots = [];
  vi.doMock('react', async () => {
    const actual = await vi.importActual<typeof import('react')>('react');
    const useState = (init: unknown) => {
      const i = cursor++;
      if (!(i in slots)) slots[i] = init;
      return [slots[i], (v: unknown) => void (slots[i] = v)];
    };
    return { ...actual, useState, default: { ...actual, useState } };
  });
  vi.stubEnv('VITE_REMOTE_AGENT', '1');
  vi.stubEnv('VITE_API_URL', `${DOOR}/agent`);
  const fetchMock = vi.fn(fetchImpl);
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => (k === 'openjarvis-conversations' ? JSON.stringify(HISTORY) : null),
    setItem: () => {},
    removeItem: () => {},
  });
  const mod = await import('./ReviewConsent');
  const { useAppStore } = await import('../lib/store');
  return { ...mod, useAppStore, fetchMock };
}

describe('review consent popup and setting', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.doUnmock('react');
  });

  it('shows the French text in full and preselects Share', async () => {
    const { ReviewConsentDialog } = await load();
    const answers: boolean[] = [];
    const el = render(() => ReviewConsentDialog({ lang: 'fr', owner: 'Sam', onAnswer: (s) => answers.push(s), onClose: () => {} })) as ReactElement;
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
    const el = render(() => ReviewConsentDialog({ lang: 'en', owner: '', onAnswer: () => {}, onClose: () => {} })) as ReactElement;
    expect(find(el, (e) => e.type === 'button' && e.props.autoFocus).props.children).toBe('Share to help');
    expect(renderToStaticMarkup(el)).toContain("Don&#x27;t share");
  });

  it('closing without choosing leaves the setting unanswered', async () => {
    const { ReviewConsentDialog, useAppStore } = await load();
    const onClose = vi.fn();
    const el = render(() => ReviewConsentDialog({ lang: 'en', owner: '', onAnswer: () => {}, onClose })) as ReactElement;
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

  it('the popup checkbox is unchecked by default and passed on only with Share', async () => {
    const { ReviewConsentDialog } = await load();
    const answers: [boolean, boolean][] = [];
    const draw = () => render(() => ReviewConsentDialog({ lang: 'en', owner: '', onAnswer: (s, h) => answers.push([s, h]), onClose: () => {} })) as ReactElement;
    const box = () => find(draw(), (e) => e.type === 'input' && e.props.type === 'checkbox');
    expect(box().props.checked).toBe(false);
    expect(renderToStaticMarkup(draw())).toContain('Also send my earlier questions and answers (everything already in this app)');
    find(draw(), (e) => e.type === 'button' && e.props.autoFocus).props.onClick();
    box().props.onChange({ target: { checked: true } });
    expect(box().props.checked).toBe(true);
    find(draw(), (e) => e.type === 'button' && e.props.autoFocus).props.onClick();
    find(draw(), (e) => e.type === 'button' && e.props.children === "Don't share").props.onClick();
    expect(answers).toEqual([[true, false], [true, true], [false, false]]);
  });

  it('the French checkbox label is verbatim', async () => {
    const { ReviewConsentDialog } = await load();
    const html = renderToStaticMarkup(render(() => ReviewConsentDialog({ lang: 'fr', owner: '', onAnswer: () => {}, onClose: () => {} })) as ReactElement);
    expect(html).toContain("Envoyer aussi mes questions et réponses précédentes (tout ce qui est déjà dans l&#x27;application)");
  });

  it('history goes only when the box is ticked and Share is chosen', async () => {
    const { answerConsent, useAppStore, fetchMock } = await load();
    answerConsent(true, false);
    answerConsent(false, true);
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(useAppStore.getState().settings.shareReviews).toBe('off');
    answerConsent(true, true);
    await new Promise((r) => setTimeout(r, 0));
    expect(useAppStore.getState().settings.shareReviews).toBe('on');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  describe('Settings button', () => {
    const run = async (fetchImpl?: () => Promise<unknown>, lang: 'en' | 'fr' = 'en') => {
      const { ReviewsSetting, fetchMock } = await load(fetchImpl);
      const draw = () => render(() => ReviewsSetting({ lang, owner: 'Sam', on: true, onToggle: () => {} })) as ReactElement;
      const label = lang === 'en' ? 'Send my earlier conversations now' : 'Envoyer mes conversations précédentes maintenant';
      expect(renderToStaticMarkup(draw())).toContain(lang === 'en' ? 'Sam can see what happened and fix it.' : 'Sam peut voir ce qui s&#x27;est passé et le corriger.');
      await find(draw(), (e) => e.type === 'button' && e.props.children === label).props.onClick();
      await new Promise((r) => setTimeout(r, 0));
      return { html: renderToStaticMarkup(draw()), fetchMock };
    };

    it('says how many were sent', async () => {
      expect((await run()).html).toContain('Sent 1.');
      expect((await run(undefined, 'fr')).html).toContain('1 envoyé(s).');
    });

    it('says the laptop could not be reached when nothing got through', async () => {
      const down = async () => {
        throw new Error('offline');
      };
      expect((await run(down)).html).toContain("Could not reach Sam&#x27;s laptop.");
      expect((await run(down, 'fr')).html).toContain("Impossible de joindre l&#x27;ordinateur de Sam.");
    });

    it('says when there was nothing to send, and when the door asked to wait', async () => {
      vi.resetModules();
      const { html } = await run(async () => ({ ok: false, status: 429 }));
      expect(html).toContain('The rest can be sent in an hour.');
      expect(html).not.toContain('Sent');
      expect((await run(async () => ({ ok: false, status: 429 }), 'fr')).html).toContain('Le reste pourra être envoyé dans une heure.');
    });
  });
});
