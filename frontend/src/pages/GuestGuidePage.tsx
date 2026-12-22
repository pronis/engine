import { useEffect, useState } from 'react';
import { BookOpen, Check, Copy, Wrench } from 'lucide-react';
import { GUIDE_LANG_KEY, guideText, savedLang, type Lang, type Section, type TabId } from '../lib/guestGuide';
import { webBuild } from '../lib/guest';

function PromptCard({ title, text, copy, copied }: { title: string; text: string; copy: string; copied: string }) {
  const [done, setDone] = useState(false);
  const onCopy = () => {
    navigator.clipboard?.writeText(text).then(() => {
      setDone(true);
      setTimeout(() => setDone(false), 2000);
    }, () => {});
  };
  return (
    <div className="rounded-lg p-3" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
      <div className="flex items-center justify-between gap-3 mb-1">
        <div className="text-xs font-semibold" style={{ color: 'var(--color-text)' }}>{title}</div>
        <button
          onClick={onCopy}
          className="inline-flex items-center gap-1 text-[11px] px-2 py-1 rounded-md cursor-pointer shrink-0"
          style={{ background: 'var(--color-surface)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
        >
          {done ? <Check size={12} /> : <Copy size={12} />}
          {done ? copied : copy}
        </button>
      </div>
      <p className="text-xs leading-relaxed break-words" style={{ color: 'var(--color-text-secondary)' }}>{text}</p>
    </div>
  );
}

function SectionCard({ s, copy, copied }: { s: Section; copy: string; copied: string }) {
  const body = { color: 'var(--color-text-secondary)' };
  return (
    <section id={s.id} className="rounded-xl p-5" style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}>
      <h2 className="text-base font-semibold mb-3" style={{ color: 'var(--color-text)' }}>{s.title}</h2>
      <div className="flex flex-col gap-3 text-sm leading-relaxed break-words" style={body}>
        {s.paragraphs?.map((p, i) => <p key={i}>{p}</p>)}
        {s.steps && (
          <ol className="list-decimal pl-5 flex flex-col gap-2">
            {s.steps.map((p, i) => <li key={i}>{p}</li>)}
          </ol>
        )}
        {s.bullets && (
          <ul className="list-disc pl-5 flex flex-col gap-2">
            {s.bullets.map((p, i) => <li key={i}>{p}</li>)}
          </ul>
        )}
        {s.prompts && (
          <div className="flex flex-col gap-2">
            {s.prompts.map((p) => <PromptCard key={p.title} {...p} copy={copy} copied={copied} />)}
          </div>
        )}
        {s.note && (
          <p
            className="rounded-lg px-3 py-2 text-[13px]"
            style={{ background: 'var(--color-accent-subtle)', color: 'var(--color-text)' }}
          >
            {s.note}
          </p>
        )}
      </div>
    </section>
  );
}

/** The Getting started page of a guest build: a plain guide and a technical one, in English or French. */
export function GuestGuidePage({ initialTab = 'guide', initialLang }: { initialTab?: TabId; initialLang?: Lang }) {
  const [tab, setTab] = useState<TabId>(initialTab);
  const [lang, setLang] = useState<Lang>(initialLang ?? savedLang());
  const t = guideText(lang, webBuild());
  // Settings links to a section (/get-started#provenance); a router navigation does not scroll to a hash itself.
  useEffect(() => {
    const id = window.location?.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView();
  }, []);
  const chooseLang = (l: Lang) => {
    setLang(l);
    try {
      localStorage.setItem(GUIDE_LANG_KEY, l);
    } catch {
      // not saved; the choice still holds until the page closes
    }
  };
  const tabs: Array<{ id: TabId; icon: typeof BookOpen }> = [
    { id: 'guide', icon: BookOpen },
    { id: 'technical', icon: Wrench },
  ];

  return (
    <div className="flex-1 overflow-y-auto" data-testid="guest-guide">
      <div className="max-w-2xl mx-auto px-4 sm:px-6 py-8 sm:py-12">
        <div className="flex items-start justify-between gap-3 mb-2">
          <h1 className="text-2xl sm:text-3xl font-bold" style={{ color: 'var(--color-text)' }}>{t.title}</h1>
          <div role="group" aria-label={t.langLabel} className="flex rounded-lg overflow-hidden shrink-0" style={{ border: '1px solid var(--color-border)' }}>
            {(['en', 'fr'] as const).map((l) => (
              <button
                key={l}
                onClick={() => chooseLang(l)}
                aria-pressed={lang === l}
                className="px-2.5 py-1 text-xs font-medium cursor-pointer"
                style={{
                  background: lang === l ? 'var(--color-accent)' : 'var(--color-surface)',
                  color: lang === l ? 'var(--color-on-accent)' : 'var(--color-text-secondary)',
                }}
              >
                {l.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
        <p className="text-sm mb-6" style={{ color: 'var(--color-text-secondary)' }}>{t.subtitle}</p>

        <div role="tablist" className="flex gap-1 mb-4 p-1 rounded-xl" style={{ background: 'var(--color-bg-secondary)' }}>
          {tabs.map(({ id, icon: Icon }) => (
            <button
              key={id}
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className="flex-1 inline-flex items-center justify-center gap-2 py-2 rounded-lg text-sm font-medium cursor-pointer"
              style={{
                background: tab === id ? 'var(--color-surface)' : 'transparent',
                color: tab === id ? 'var(--color-text)' : 'var(--color-text-secondary)',
                boxShadow: tab === id ? '0 1px 2px rgba(0,0,0,0.08)' : 'none',
              }}
            >
              <Icon size={15} />
              {t.tabs[id]}
            </button>
          ))}
        </div>
        <p className="text-xs mb-5" style={{ color: 'var(--color-text-secondary)' }}>{t.tabIntro[tab]}</p>

        <div role="tabpanel" className="flex flex-col gap-4">
          {t.sections[tab].map((s) => <SectionCard key={s.id} s={s} copy={t.copy} copied={t.copied} />)}
        </div>
      </div>
    </div>
  );
}
