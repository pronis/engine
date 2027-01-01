import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react';
import { Check, MessageSquare, RotateCw, Star, Undo2, X } from 'lucide-react';
import {
  answerSuggestion, loadProspects, NOTE_MAX, showNews, starNews, useProspects,
  type Clipping, type Feedback, type NewsRange, type Phase, type Suggestion,
} from '../lib/prospects';
import { startTalk, useTalkLive } from '../lib/talkLive';

const muted = { color: 'var(--color-text-secondary)' };
const faint = { color: 'var(--color-text-tertiary)' };
const OFF = 'Events and news is off on this box. Switch it on in the cockpit: open the Marketplace and turn on Events and news.';

/** "Sat 2 Jan" from the store's ISO day, read as a local date (no time zone shift). */
function shortDay(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
}

/** "14:05" today, "Sat 2 Jan 14:05" another day: when the phone kept the lists shown. */
function keptWhen(at: number): string {
  const d = new Date(at);
  const time = d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })} ${time}`;
}

const hostOf = (url: string): string => {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; }
};

// In the Android app a plain link would load inside the app's own window: hand it to the system browser.
function openOutside(e: MouseEvent<HTMLAnchorElement>, url: string): void {
  if (!(window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__) return;
  e.preventDefault();
  void import('@tauri-apps/plugin-opener').then(({ openUrl }) => openUrl(url));
}

// Event links come from scraped pages: only a web address becomes a link.
const web = (url?: string): url is string => !!url && /^https?:\/\//i.test(url);

function Out({ url, children, className }: { url?: string; children: ReactNode; className?: string }) {
  if (!web(url)) return <span className={className}>{children}</span>;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" onClick={(e) => openOutside(e, url)}
      className={`underline-offset-2 hover:underline focus-visible:underline rounded focus-visible:outline-2 focus-visible:outline-offset-2 ${className ?? ''}`}
      style={{ color: 'var(--color-text)', outlineColor: 'var(--color-accent)' }}>
      {children}
    </a>
  );
}

function Note({ children, alert }: { children: ReactNode; alert?: boolean }) {
  return <p className="text-sm py-2" role={alert ? 'alert' : undefined} style={alert ? { color: 'var(--color-error)' } : muted}>{children}</p>;
}

/** The state a section shows instead of its list, or null when the list itself is to be drawn. */
function Waiting({ phase, empty, children }: { phase: Phase; empty: string; children: ReactNode }) {
  if (phase === 'off') return <Note>{OFF}</Note>;
  // A list the phone kept stays on screen while the box is asked again.
  if (children) return <>{children}</>;
  if (phase === 'loading') return <div aria-busy="true" aria-live="polite"><Note>Loading…</Note></div>;
  return <Note>{phase === 'ready' ? empty : 'Not read: the box did not answer. Refresh to ask again.'}</Note>;
}

const lined = 'flex items-center justify-center gap-1.5 min-h-11 rounded-lg cursor-pointer disabled:opacity-40 disabled:cursor-default focus-visible:outline-2 focus-visible:outline-offset-2';
const linedStyle = { background: 'transparent', color: 'var(--color-text)', border: '1px solid var(--color-border)', outlineColor: 'var(--color-accent)' };
const pressedStyle = { ...linedStyle, background: 'var(--color-accent-subtle)', border: '1px solid var(--color-accent)' };

/** What is typed about one suggestion before it is saved; null while its form is closed. */
function useFeedback(e: Suggestion) {
  const [draft, setDraft] = useState<Feedback | null>(null);
  const was = e.feedback ?? { want: '' as const, note: '' };
  const said = draft && { want: draft.want, note: draft.note.trim().replace(/\s+/g, ' ') }; // as the box stores it
  // Once the box's list carries what was sent, the form has done its job.
  const saved = !!said && said.want === was.want && said.note === was.note;
  const changed = said && !saved ? said : undefined;
  const sent = useRef(false);
  const opener = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!sent.current || !saved) return;
    sent.current = false;
    setDraft(null);
    // The focus in the form goes back to the button that opened it, unless the owner has moved on to another card.
    const at = document.activeElement;
    if (!at || at === document.body || at.closest('form')?.id === `feedback-${e.id}`) opener.current?.focus();
  }, [saved]);
  return {
    draft, setDraft, changed, opener,
    toggle: () => setDraft(draft ? null : was),
    /** Answer the card, taking along what is typed: a reason is never lost to the button beside it. */
    answer: (status: 'accepted' | 'refused' | 'pending' | null) => { sent.current = answerSuggestion(e.id, status, changed); },
  };
}

function FeedbackForm({ e, form, busy }: { e: Suggestion; form: ReturnType<typeof useFeedback>; busy: boolean }) {
  const { draft, setDraft, changed } = form;
  if (!draft) {
    const said = e.feedback && [e.feedback.want === 'more' ? 'More like this' : e.feedback.want === 'less' ? 'Less like this' : '', e.feedback.note].filter(Boolean).join(': ');
    return said ? <p className="text-sm mt-2 break-words" style={muted}>You said: {said}</p> : null;
  }
  const id = `feedback-${e.id}`;
  return (
    <form id={id} className="mt-3 flex flex-col gap-2" onSubmit={(ev) => { ev.preventDefault(); if (changed && !busy) form.answer(null); }}>
      <div role="group" aria-label={`Feedback on ${e.title}`} className="flex gap-2">
        {(['more', 'less'] as const).map((want) => (
          <button key={want} type="button" aria-pressed={draft.want === want} onClick={() => setDraft({ ...draft, want: draft.want === want ? '' : want })}
            className={`flex-1 px-2 text-sm ${lined}`} style={draft.want === want ? pressedStyle : linedStyle}>
            {want === 'more' ? 'More like this' : 'Less like this'}
          </button>
        ))}
      </div>
      <label className="text-sm" style={muted} htmlFor={`${id}-note`}>Why? (optional)</label>
      <textarea id={`${id}-note`} rows={2} maxLength={NOTE_MAX} value={draft.note} onChange={(ev) => setDraft({ ...draft, note: ev.target.value })}
        className="w-full p-2 rounded-lg text-base resize-none focus-visible:outline-2"
        style={{ background: 'var(--color-bg)', color: 'var(--color-text)', border: '1px solid var(--color-border)', outlineColor: 'var(--color-accent)' }} />
      <div className="flex items-center gap-3">
        <p className="text-xs flex-1" style={muted}>The next search for events reads this.</p>
        <button type="submit" disabled={busy || !changed} className={`shrink-0 px-3 text-sm ${lined}`} style={linedStyle}>Save feedback</button>
      </div>
    </form>
  );
}

function FeedbackButton({ e, form }: { e: Suggestion; form: ReturnType<typeof useFeedback> }) {
  return (
    <button ref={form.opener} type="button" onClick={form.toggle} aria-expanded={!!form.draft} aria-controls={form.draft ? `feedback-${e.id}` : undefined}
      aria-label={`Feedback on ${e.title}`} title="More or less like this, and why"
      className="shrink-0 flex items-center justify-center min-h-11 min-w-11 rounded-lg cursor-pointer focus-visible:outline-2"
      style={{ ...muted, outlineColor: 'var(--color-accent)' }}>
      <MessageSquare size={16} aria-hidden />
    </button>
  );
}

function SuggestionCard({ e, busy, saving, failed }: { e: Suggestion; busy: boolean; saving: boolean; failed: string }) {
  const form = useFeedback(e);
  const facts = [e.where, e.cost, e.deadline && `book by ${shortDay(e.deadline)}`].filter(Boolean).join(' · ');
  const button = `flex-1 px-2 ${lined}`;
  return (
    <li className="p-3 rounded-lg" data-suggestion={e.id}
      style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <Out url={e.url} className="font-medium break-words">{e.title}</Out>
          <div className="text-sm mt-0.5" style={muted}>
            {shortDay(e.date)}{e.start ? ` ${e.start}` : ''}{e.end ? `–${e.end}` : ''}
          </div>
        </div>
        {e.score !== undefined && (
          <span className="text-xs tabular-nums shrink-0 px-1.5 py-0.5 rounded" style={{ ...muted, border: '1px solid var(--color-border)' }}
            title="How well it fits your notes, out of 10">{e.score}/10<span className="sr-only"> fit with your notes</span></span>
        )}
      </div>
      {facts && <div className="text-sm mt-1 break-words" style={muted}>{facts}</div>}
      {e.clash && <div className="text-sm mt-1" style={{ color: 'var(--color-warning)' }}>Clashes with {e.clash}</div>}
      {e.why && <p className="text-sm mt-2 break-words" style={{ color: 'var(--color-text)' }}>{e.why}</p>}
      <FeedbackForm e={e} form={form} busy={busy} />
      <div className="flex gap-2 mt-3">
        <button type="button" onClick={() => form.answer('accepted')} disabled={busy} aria-label={saving ? `Saving ${e.title}` : `Accept ${e.title}`}
          className={button} style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none', outlineColor: 'var(--color-accent)' }}>
          <Check size={16} className="shrink-0" aria-hidden /> {saving ? 'Saving…' : 'Accept'}
        </button>
        <button type="button" onClick={() => form.answer('refused')} disabled={busy} aria-label={`Refuse ${e.title}`}
          className={button} style={linedStyle}>
          <X size={16} className="shrink-0" aria-hidden /> Refuse
        </button>
        <FeedbackButton e={e} form={form} />
      </div>
      {failed && <p className="text-sm mt-2" role="alert" style={{ color: 'var(--color-error)' }}>{failed}</p>}
    </li>
  );
}

function AcceptedRow({ e, busy, failed }: { e: Suggestion; busy: boolean; failed: string }) {
  const form = useFeedback(e);
  return (
    <li className="py-2" data-accepted={e.id} style={{ borderTop: '1px solid var(--color-border)' }}>
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <Out url={e.url} className="text-sm break-words">{e.title}</Out>
          <div className="text-xs" style={muted}>{shortDay(e.date)}{e.start ? ` ${e.start}` : ''}{e.where ? ` · ${e.where}` : ''}</div>
        </div>
        <FeedbackButton e={e} form={form} />
        <button type="button" onClick={() => form.answer('pending')} disabled={busy} aria-label={`Take back ${e.title}`}
          title="Take the answer back: it waits for an answer again"
          className="shrink-0 flex items-center justify-center min-h-11 min-w-11 rounded-lg cursor-pointer disabled:opacity-40 focus-visible:outline-2"
          style={{ ...muted, outlineColor: 'var(--color-accent)' }}>
          <Undo2 size={16} aria-hidden />
        </button>
      </div>
      <FeedbackForm e={e} form={form} busy={busy} />
      {failed && <p className="text-sm mt-1" role="alert" style={{ color: 'var(--color-error)' }}>{failed}</p>}
    </li>
  );
}

function ClippingRow({ c, held, failed }: { c: Clipping; held: boolean; failed: string }) {
  const when = c.published ? new Date(c.published) : null;
  const meta = [hostOf(c.feed), when && !Number.isNaN(when.getTime()) ? when.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : '', `${c.score}/10`]
    .filter(Boolean).join(' · ');
  return (
    <li className="py-2.5" style={{ borderTop: '1px solid var(--color-border)' }}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <Out url={c.url} className="text-sm font-medium break-words">{c.title}</Out>
          <div className="text-xs mt-0.5 tabular-nums" style={muted}>{meta}</div>
        </div>
        {c.starred !== undefined && (
          <button type="button" onClick={() => { if (!held) starNews(c); }} aria-disabled={held} aria-pressed={c.starred} aria-label={`Star ${c.title}`}
            title={c.starred ? 'Take the star back' : 'Keep this in Starred'}
            className="shrink-0 -mt-2 -mr-2 flex items-center justify-center min-h-11 min-w-11 rounded-lg cursor-pointer aria-disabled:cursor-default focus-visible:outline-2"
            style={{ color: c.starred ? 'var(--color-accent)' : 'var(--color-text-secondary)', outlineColor: 'var(--color-accent)' }}>
            <Star size={18} fill={c.starred ? 'currentColor' : 'none'} aria-hidden />
          </button>
        )}
      </div>
      {failed && <p className="text-sm mt-1" role="alert" style={{ color: 'var(--color-error)' }}>{failed}</p>}
      {c.why && <p className="text-sm mt-1 break-words" style={muted}>{c.why}</p>}
    </li>
  );
}

const RANGES: { id: NewsRange; label: string; empty: string }[] = [
  { id: 'day', label: 'Latest', empty: 'No news graded yet. The news job grades new items on its next run.' },
  { id: 'week', label: 'Week', empty: 'No news graded in the last 7 days.' },
  { id: 'month', label: 'Month', empty: 'No news graded in the last 30 days.' },
  { id: 'starred', label: 'Starred', empty: 'Nothing starred yet. Press the star on a news item to keep it here.' },
];

const TABS = [{ id: 'events', label: 'Events' }, { id: 'news', label: 'News' }] as const;
export type Tab = (typeof TABS)[number]['id'];

/** The tab an arrow, Home or End key moves to (WAI-ARIA tabs), or null for any other key. */
export function tabForKey(current: Tab, key: string): Tab | null {
  const i = TABS.findIndex((t) => t.id === current);
  let to: number;
  switch (key) {
    case 'ArrowRight': to = i + 1; break;
    case 'ArrowLeft': to = i - 1; break;
    case 'Home': to = 0; break;
    case 'End': to = TABS.length - 1; break;
    default: return null;
  }
  return TABS[(to + TABS.length) % TABS.length].id;
}

export default function ProspectsPage() {
  const p = useProspects();
  const [tab, setTab] = useState<Tab>('events');
  const tabRefs = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});
  // The panels share one scroller: each tab keeps its own place in it.
  const scroller = useRef<HTMLDivElement>(null);
  const scrolled = useRef<Partial<Record<Tab, number>>>({});
  const show = (to: Tab) => {
    if (to === tab) return;
    if (scroller.current) scrolled.current[tab] = scroller.current.scrollTop;
    setTab(to);
  };
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = scrolled.current[tab] ?? 0;
  }, [tab]);
  const { status } = useTalkLive();
  // The socket opens at start for the owner (App.tsx); this covers a page reached before that ran.
  useEffect(() => startTalk(), []);
  // Read again whenever the link comes back, so a page opened offline fills in by itself.
  useEffect(() => loadProspects(), [status]);

  // Cards the box has not confirmed (its copy, an unreachable box, a door that never answers) may be old: held.
  const busy = !!p.answering || p.events === 'loading' || p.events === 'unreachable' || p.eventsKept || status !== 'live';
  const failedFor = (id: string) => (p.failed?.id === id ? p.failed.message : '');
  const bothOff = p.events === 'off' && p.news === 'off';
  const away = p.events === 'unreachable' || p.news === 'unreachable';
  // With the box away and nothing read yet, the note above is the whole page.
  const nothingShown = away && p.newsRange === 'day' && !p.pending.length && !p.accepted.length && !p.clippings.length;
  const newsAside = p.news === 'off' || !p.clippings.length ? undefined
    : p.newsRange === 'week' ? 'The last 7 days, most relevant first'
    : p.newsRange === 'month' ? 'The last 30 days, most relevant first'
    : p.newsRange === 'starred' ? 'What you starred, most relevant first'
    : p.newsDay ? (p.newsToday ? "Today's news" : `News from ${shortDay(p.newsDay)}`) : undefined;
  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    // A modified arrow is the system's (Alt+Left goes back), never a tab switch.
    const to = e.altKey || e.ctrlKey || e.metaKey ? null : tabForKey(tab, e.key);
    if (!to) return;
    e.preventDefault();
    show(to);
    tabRefs.current[to]?.focus();
  };
  const tabsShown = !bothOff && !nothingShown;

  return (
    <div className="flex flex-col h-full min-w-0 overflow-hidden" data-prospects>
      <header className="flex items-center gap-2 px-3 py-2 shrink-0" style={{ borderBottom: '1px solid var(--color-border)' }}>
        <h1 className="min-w-0 flex-1 text-sm font-medium truncate pl-1" style={{ color: 'var(--color-text)' }}>Events and news</h1>
        <button type="button" onClick={() => loadProspects()} aria-label="Refresh" title="Ask the box again"
          className="p-2 min-h-11 min-w-11 flex items-center justify-center rounded-lg cursor-pointer focus-visible:outline-2"
          style={{ color: 'var(--color-text-secondary)', outlineColor: 'var(--color-accent)' }}>
          <RotateCw size={18} aria-hidden />
        </button>
      </header>

      {tabsShown && (
        <div className="shrink-0 px-4 pt-3 pb-1">
          <div role="tablist" aria-label="Events and news" onKeyDown={onTabKey}
            className="max-w-2xl mx-auto flex gap-1 p-1 rounded-xl" style={{ background: 'var(--color-bg-secondary)' }}>
            {TABS.map(({ id, label }) => (
              <button key={id} type="button" role="tab" id={`prospects-tab-${id}`} aria-controls={`prospects-${id}`}
                aria-selected={tab === id} tabIndex={tab === id ? 0 : -1} onClick={() => show(id)}
                ref={(el) => { tabRefs.current[id] = el; }}
                className="flex-1 inline-flex items-center justify-center min-h-11 rounded-lg text-sm font-medium cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2"
                style={{
                  background: tab === id ? 'var(--color-surface)' : 'transparent',
                  color: tab === id ? 'var(--color-text)' : 'var(--color-text-secondary)',
                  boxShadow: tab === id ? '0 1px 2px rgba(0,0,0,0.08)' : 'none',
                  outlineColor: 'var(--color-accent)',
                }}>
                {label}
                {id === 'events' && p.pending.length > 0 && (
                  <><span className="ml-1.5 text-xs tabular-nums" style={muted} aria-hidden>{p.pending.length}</span><span className="sr-only">, {p.pending.length} waiting</span></>
                )}
              </button>
            ))}
          </div>
        </div>
      )}

      <div ref={scroller} className="flex-1 overflow-y-auto">
        <div className="max-w-2xl mx-auto px-4 py-4">
          {away && (
            <div className="mb-6 p-3 rounded-lg text-sm flex flex-col items-start gap-3" role="status"
              style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}>
              <p>{p.note || 'The box is not connected.'}</p>
              {p.keptAt !== null && <p style={muted}>Showing what this phone kept at {keptWhen(p.keptAt)}.</p>}
              <button type="button" onClick={() => loadProspects()} className="shrink-0 px-3 min-h-11 rounded-lg cursor-pointer focus-visible:outline-2"
                style={{ border: '1px solid var(--color-border)', color: 'var(--color-text)', outlineColor: 'var(--color-accent)' }}>
                Try again
              </button>
            </div>
          )}

          {!away && p.keptAt !== null && (
            <p className="text-xs mb-3" role="status" style={faint}>Kept at {keptWhen(p.keptAt)}{p.events === 'loading' || p.news === 'loading' ? ', asking the box for the latest…' : p.eventsKept ? '. Answers wait until the box sends its list.' : '.'}</p>
          )}
          {bothOff ? <Note>{OFF}</Note> : !nothingShown && <>
          <div role="tabpanel" id="prospects-events" aria-labelledby="prospects-tab-events" tabIndex={0} hidden={tab !== 'events'}>
            {p.eventsNote && <Note alert>{p.eventsNote}</Note>}
            <Waiting phase={p.events} empty="No suggestions waiting. The events job adds new ones on its next run.">
              {p.pending.length > 0 && (
                <ul className="flex flex-col gap-3">
                  {p.pending.map((e) => (
                    <SuggestionCard key={e.id} e={e} busy={busy} saving={p.answering === e.id} failed={failedFor(e.id)} />
                  ))}
                </ul>
              )}
            </Waiting>
            {p.accepted.length > 0 && p.events !== 'off' && (
              <>
                <h2 className="text-sm font-semibold mt-6 mb-1" style={{ color: 'var(--color-text)' }}>Coming up</h2>
                <ul>
                  {p.accepted.map((e) => <AcceptedRow key={e.id} e={e} busy={busy} failed={failedFor(e.id)} />)}
                </ul>
              </>
            )}
          </div>

          <div role="tabpanel" id="prospects-news" aria-labelledby="prospects-tab-news" tabIndex={0} hidden={tab !== 'news'}>
            {p.news !== 'off' && (
              <div role="group" aria-label="Which news" className="flex gap-2 mb-3">
                {RANGES.map(({ id, label }) => (
                  <button key={id} type="button" aria-pressed={p.newsRange === id} onClick={() => showNews(id)}
                    className="flex-1 min-h-11 px-1 rounded-lg text-sm cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2"
                    style={p.newsRange === id ? pressedStyle : linedStyle}>
                    {label}
                  </button>
                ))}
              </div>
            )}
            {newsAside && <p className="text-xs mb-1" style={muted}>{newsAside}</p>}
            {p.newsNote && <Note alert>{p.newsNote}</Note>}
            <Waiting phase={p.news} empty={p.newsNote ? '' : RANGES.find((r) => r.id === p.newsRange)!.empty}>
              {p.clippings.length > 0 && <ul>{p.clippings.map((c, i) => (
                <ClippingRow key={`${i}:${c.url}`} c={c} held={status !== 'live' || p.starring.includes(c.url)} failed={p.starFailed?.url === c.url ? p.starFailed.message : ''} />
              ))}</ul>}
            </Waiting>
          </div>
          </>}
        </div>
      </div>
    </div>
  );
}
