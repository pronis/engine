import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** The page and its storage, with Android's side when `status` is given. */
const page = (status?: string, mic = true) => {
  const win = Object.assign(new EventTarget(), {
    location: { pathname: '/' },
    ...(status && { HaiAssistant: { status: () => status, mic: () => mic, askMic: vi.fn(), choose: vi.fn() } }),
  });
  vi.stubGlobal('window', win);
  vi.stubGlobal('document', Object.assign(new EventTarget(), { visibilityState: 'visible' }));
  return win;
};
beforeEach(() => {
  vi.resetModules();
  const kept = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('Settings, Phone assistant', () => {
  const show = async () => {
    const { PhoneAssistantSection } = await import('../components/PhoneAssistantSection');
    return renderToStaticMarkup(<PhoneAssistantSection frame={(b) => <section>{b}</section>} Row={({ label, children }) => <div><b>{label}</b>{children}</div>} />);
  };
  it('is absent in a browser and before Android 12', async () => {
    page();
    expect(await show()).toBe('');
    page('unsupported');
    expect(await show()).toBe('');
  });
  it('asks for what is missing: the role, the microphone', async () => {
    page('off', false);
    const html = await show();
    expect(html).toContain('>Choose<');
    expect(html).toContain('>Allow<');
  });
  it('says so once Pronis is the assistant', async () => {
    page('on');
    const html = await show();
    expect(html).toContain('Pronis is your phone’s assistant');
    expect(html).not.toContain('>Allow<');
  });
});

describe('the app behind the panel', () => {
  /** What the panel, another page of this origin, wrote meanwhile. */
  const written = () => {
    localStorage.setItem('openjarvis-settings', JSON.stringify({ assistSpeak: false }));
    localStorage.setItem('openjarvis-conversations', JSON.stringify({ version: 1, activeId: null, conversations: {
      c1: { id: 'c1', title: 'From the panel', createdAt: 1, updatedAt: 2, model: 'm', messages: [{ id: 'a', role: 'user', content: 'hi', timestamp: 1 }] } } }));
  };
  it('shows the chat the panel kept when it is opened from there', async () => {
    const win = page('on');
    const { followPanel } = await import('./assistant');
    const { useAppStore } = await import('./store');
    const go = vi.fn();
    const stop = followPanel(go);
    written();
    win.dispatchEvent(new CustomEvent('pronis-open', { detail: '/chat/c1' }));
    expect(useAppStore.getState().activeId).toBe('c1');
    expect(useAppStore.getState().messages.map((m) => m.content)).toEqual(['hi']);
    expect(go).toHaveBeenCalledWith('/');
    stop();
  });
  it('reads the panel’s chats and settings when it is back in front, never over an answer it is writing', async () => {
    page('on');
    const { followPanel } = await import('./assistant');
    const { useAppStore } = await import('./store');
    followPanel(vi.fn());
    written();
    useAppStore.setState((s) => ({ streamState: { ...s.streamState, isStreaming: true } }));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(useAppStore.getState().conversations).toEqual([]);
    useAppStore.setState((s) => ({ streamState: { ...s.streamState, isStreaming: false } }));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(useAppStore.getState().conversations.map((c) => c.title)).toEqual(['From the panel']);
    expect(useAppStore.getState().settings.assistSpeak).toBe(false);
  });
  it('shows what the panel writes while it is open over the app, the open chat’s messages too', async () => {
    const win = page('on');
    const { followPanel } = await import('./assistant');
    const { useAppStore } = await import('./store');
    const stop = followPanel(vi.fn());
    useAppStore.setState({ activeId: 'c1', messages: [] });
    written();
    win.dispatchEvent(new Event('storage'));
    expect(useAppStore.getState().messages.map((m) => m.content)).toEqual(['hi']);
    stop();
  });
});
