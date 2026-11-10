// Android suspends a backgrounded WebView: its sockets die and the fetch that was
// in flight rejects with a bare network error. A request or poll that was cut
// while the page was hidden is not a real failure; callers retry it once the page
// is back instead of showing the error.

/** The radio needs a moment after the app returns before a request can pass. */
export const RESUME_SETTLE_MS = 1000;

export interface HiddenWatch {
  /** True when the page was hidden at any point since the watch began, or is now. */
  cut(): boolean;
  stop(): void;
}

export function watchHidden(): HiddenWatch {
  if (typeof document === 'undefined') return { cut: () => false, stop: () => {} };
  let hidden = document.hidden;
  const onChange = () => {
    if (document.hidden) hidden = true;
  };
  document.addEventListener('visibilitychange', onChange);
  return {
    cut: () => hidden || document.hidden,
    stop: () => document.removeEventListener('visibilitychange', onChange),
  };
}

/** Resolves once the page is visible and the network has had a moment to settle. */
export function whenResumed(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException('Aborted', 'AbortError'));
    if (signal?.aborted) return abort();
    const settle = () => {
      const t = setTimeout(done, RESUME_SETTLE_MS);
      signal?.addEventListener('abort', () => {
        clearTimeout(t);
        abort();
      });
    };
    const done = () => resolve();
    if (typeof document === 'undefined' || !document.hidden) return settle();
    const onChange = () => {
      if (document.hidden) return;
      document.removeEventListener('visibilitychange', onChange);
      settle();
    };
    document.addEventListener('visibilitychange', onChange);
    signal?.addEventListener('abort', () => {
      document.removeEventListener('visibilitychange', onChange);
      abort();
    });
  });
}
