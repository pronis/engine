import { beforeEach, describe, expect, it, vi } from 'vitest';

let tauri = true;
let streaming = false;
vi.mock('./api', () => ({ isTauri: () => tauri }));
vi.mock('./store', () => ({
  useAppStore: { getState: () => ({ streamState: { isStreaming: streaming } }) },
}));

import { watchClose, type CloseWindow } from './closeGuard';

function fakeWindow() {
  let handler: ((e: { preventDefault(): void }) => void | Promise<void>) | undefined;
  const win: CloseWindow = {
    onCloseRequested: async (h) => {
      handler = h;
      return () => {};
    },
  };
  const close = () => {
    const e = { preventDefault: vi.fn() };
    void handler!(e);
    return e.preventDefault;
  };
  return { win, close };
}

describe('the close prompt', () => {
  beforeEach(() => {
    tauri = true;
    streaming = false;
  });

  it('holds the close back and asks while an answer streams on the desktop', async () => {
    const { win, close } = fakeWindow();
    const ask = vi.fn();
    await watchClose(win, ask);
    streaming = true;
    const prevent = close();
    expect(prevent).toHaveBeenCalledTimes(1);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('lets the window close when no answer is running, reading the state at the close', async () => {
    const { win, close } = fakeWindow();
    const ask = vi.fn();
    await watchClose(win, ask);
    streaming = true;
    streaming = false;
    expect(close()).not.toHaveBeenCalled();
    expect(ask).not.toHaveBeenCalled();
  });

  it('never asks outside the desktop app (web and Android builds)', async () => {
    const { win, close } = fakeWindow();
    const ask = vi.fn();
    await watchClose(win, ask);
    tauri = false;
    streaming = true;
    expect(close()).not.toHaveBeenCalled();
    expect(ask).not.toHaveBeenCalled();
  });
});
