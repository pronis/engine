import { desktopDoorToken } from '../lib/door';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import {
  CustomEndpointSetup,
  FriendDoorActions,
  FriendDoorSetup,
  friendSource,
  InferenceRecoveryButton,
  InferenceSourceChooser,
  OllamaConsent,
  inferenceSetupReducer,
  persistAndStartInferenceSource,
  type InferenceSourceSubmission,
} from './InferenceSourceSetup';

describe('first-run inference source navigation', () => {
  it('requires a second, explicit confirmation before local setup', () => {
    expect(inferenceSetupReducer('choose', 'choose_ollama')).toBe('ollama');
    expect(inferenceSetupReducer('ollama', 'back')).toBe('choose');
  });

  it('lets custom endpoint setup cancel safely back to the chooser', () => {
    expect(inferenceSetupReducer('choose', 'choose_custom')).toBe('custom');
    expect(inferenceSetupReducer('custom', 'back')).toBe('choose');
  });

  it('renders both sources without claiming either has started', () => {
    const html = renderToStaticMarkup(<InferenceSourceChooser onChoose={vi.fn()} />);

    expect(html).toContain('Local Ollama');
    expect(html).toContain('OpenAI-compatible server');
    expect(html).toContain('Nothing is installed, started, or downloaded until you confirm');
    expect(html).not.toContain('Starting local setup');
  });

  it('discloses the model download and offers a no-op back path', () => {
    const html = renderToStaticMarkup(
      <OllamaConsent onBack={vi.fn()} onConfirm={vi.fn()} />,
    );

    expect(html).toContain('may download one model');
    expect(html).toContain('several gigabytes');
    expect(html).toContain('Going back leaves Ollama stopped');
    expect(html).toContain('Use Ollama and continue');
    expect(html).toContain('Back');
  });

  it('requires endpoint coordinates and keeps an explicit cancel control', () => {
    const html = renderToStaticMarkup(
      <CustomEndpointSetup onCancel={vi.fn()} onConfirm={vi.fn()} />,
    );

    expect(html).toContain('Server URL');
    expect(html).toContain('Model ID');
    expect(html).toMatch(/aria-label="Server URL"[^>]*required/);
    expect(html).toMatch(/aria-label="Model ID"[^>]*required/);
    expect(html).toContain('Ollama will not start or download models');
    expect(html).toContain('Cancel');
  });

  it('renders a source-change recovery action with a guarded busy state', () => {
    const ready = renderToStaticMarkup(
      <InferenceRecoveryButton recovering={false} onChange={vi.fn()} />,
    );
    const stopping = renderToStaticMarkup(
      <InferenceRecoveryButton recovering onChange={vi.fn()} />,
    );

    expect(ready).toContain('Change inference source');
    expect(ready).not.toMatch(/ disabled(?:=""|>)/);
    expect(stopping).toContain('Stopping setup...');
    expect(stopping).toMatch(/ disabled(?:=""|>)/);
  });
});

describe('first-run inference source persistence', () => {
  it('persists the exact choice before requesting backend startup', async () => {
    const calls: string[] = [];
    const persist = vi.fn(async (source: InferenceSourceSubmission) => {
      calls.push(`persist:${source.kind}`);
    });
    const start = vi.fn(async () => {
      calls.push('start');
    });

    await persistAndStartInferenceSource(
      { kind: 'custom', host: 'http://localhost:1234', model: 'local-model', engine: 'lmstudio' },
      persist,
      start,
    );

    expect(calls).toEqual(['persist:custom', 'start']);
    expect(persist).toHaveBeenCalledWith({
      kind: 'custom',
      host: 'http://localhost:1234',
      model: 'local-model',
      engine: 'lmstudio',
    });
  });

  it('forgets the desktop door token once the source is saved, and when the start fails', async () => {
    const invoke = vi.fn(async () => ['https://a.example', 'pdt_a'] as [string, string]);
    expect((await desktopDoorToken(invoke)).token).toBe('pdt_a');
    await persistAndStartInferenceSource({ kind: 'ollama' }, async () => {}, async () => {});
    expect((await desktopDoorToken(invoke)).token).toBe('pdt_a');
    expect(invoke).toHaveBeenCalledTimes(2);
    await expect(
      persistAndStartInferenceSource({ kind: 'ollama' }, async () => {}, async () => { throw new Error('boom'); }, async () => {}),
    ).rejects.toThrow('boom');
    await desktopDoorToken(invoke);
    expect(invoke).toHaveBeenCalledTimes(3);
  });

  it('does not start anything when persistence fails', async () => {
    const persist = vi.fn(async () => {
      throw new Error('secure storage unavailable');
    });
    const start = vi.fn(async () => {});

    await expect(
      persistAndStartInferenceSource({ kind: 'ollama' }, persist, start),
    ).rejects.toThrow('secure storage unavailable');
    expect(start).not.toHaveBeenCalled();
  });

  it('rolls a staged choice back when startup rejects', async () => {
    const calls: string[] = [];
    const persist = vi.fn(async () => {
      calls.push('persist');
    });
    const start = vi.fn(async () => {
      calls.push('start');
      throw new Error('endpoint unavailable');
    });
    const rollback = vi.fn(async () => {
      calls.push('rollback');
    });

    await expect(
      persistAndStartInferenceSource(
        { kind: 'custom', host: 'http://localhost:1234', model: 'missing' },
        persist,
        start,
        rollback,
      ),
    ).rejects.toThrow('endpoint unavailable');
    expect(calls).toEqual(['persist', 'start', 'rollback']);
  });
});

describe('a friend\'s Pronis as a first-run choice', () => {
  it('is a third card, and the local card asks for no Ollama install: the app carries its own', () => {
    const html = renderToStaticMarkup(<InferenceSourceChooser onChoose={vi.fn()} />);
    expect(html).toContain('A friend&#x27;s Pronis');
    expect(html).not.toContain('install Ollama');
    expect(html).not.toContain('ollama.com');
  });

  it('navigates to the friend step and back', () => {
    expect(inferenceSetupReducer('choose', 'choose_friend')).toBe('friend');
    expect(inferenceSetupReducer('friend', 'back')).toBe('choose');
  });

  it('asks for the address and says nothing is installed', () => {
    const html = renderToStaticMarkup(<FriendDoorSetup onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(html).toMatch(/aria-label="Friend(&#x27;|')s address"[^>]*required/);
    expect(html).toContain('Sharing panel');
    expect(html).toContain('Nothing is installed or downloaded');
    expect(html).toContain('Cancel');
  });

  it('says a website address signs in with Google in the browser', () => {
    const html = renderToStaticMarkup(<FriendDoorSetup onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(html).toContain('you sign in with Google in your browser');
  });

  it('offers one primary action: Sign in with Google while a sign-in is offered, no Connect', () => {
    const html = renderToStaticMarkup(
      <FriendDoorActions signIn="https://friend.example" waiting={false} reading={false} busy={false} disabled={false} onSignIn={vi.fn()} onCancelSignIn={vi.fn()} />,
    );
    expect(html).toContain('Sign in with Google');
    expect(html).not.toContain('Connect');
  });

  it('hides Connect while the browser sign-in is under way', () => {
    const html = renderToStaticMarkup(
      <FriendDoorActions signIn="https://friend.example" waiting reading={false} busy={false} disabled onSignIn={vi.fn()} onCancelSignIn={vi.fn()} />,
    );
    expect(html).toContain('Finish signing in');
    expect(html).not.toContain('Sign in with Google');
    expect(html).not.toContain('Connect');
  });

  it('shows Connect, and no sign-in button, once the address is edited (signIn cleared)', () => {
    const html = renderToStaticMarkup(
      <FriendDoorActions signIn="" waiting={false} reading={false} busy={false} disabled={false} onSignIn={vi.fn()} onCancelSignIn={vi.fn()} />,
    );
    expect(html).toContain('Connect');
    expect(html).not.toContain('Sign in with Google');
  });

  it('reads the model from the door and saves a door source with the generic engine', async () => {
    const readModel = vi.fn(async () => 'friend-model');
    expect(await friendSource('https://friend-box.example:18710/', readModel)).toEqual({
      source: { kind: 'custom', host: 'https://friend-box.example:18710', model: 'friend-model', engine: 'lmstudio', door: true },
    });
    expect(readModel).toHaveBeenCalledWith('https://friend-box.example:18710');
  });

  it('says why in plain words when the door cannot be read, and saves nothing', async () => {
    const result = await friendSource('https://friend-box.example:18710', async () => {
      throw new Error("This computer is not on your friend's list yet.");
    });
    expect(result).toEqual({ problem: "This computer is not on your friend's list yet." });
  });

  it('refuses a plain-http or malformed address before asking anyone', async () => {
    const readModel = vi.fn(async () => 'm');
    for (const bad of ['http://friend-box.example:18710', 'not an address', 'https://friend-box.example:18710/some/path']) {
      const result = await friendSource(bad, readModel);
      expect('problem' in result && result.problem).toContain('does not look like an address');
    }
    expect(readModel).not.toHaveBeenCalled();
  });

  it('asks for a sign-in when a friend\'s website (https, no port) refuses an unsigned app', async () => {
    const msg = 'Your friend’s Pronis has a website. Sign in there to connect this computer.';
    const result = await friendSource('https://friend.example', async () => { throw new Error(msg); });
    expect(result).toEqual({ signIn: 'https://friend.example', problem: msg });
    // a signed-out token on the same site is asked the same way
    const out = await friendSource('https://friend.example', async () => { throw new Error('Signed out of your friend’s Pronis: sign in again.'); });
    expect('signIn' in out && out.signIn).toBe('https://friend.example');
  });

  it('never offers a sign-in for a tailnet door, even when the text matches', async () => {
    const msg = 'Your friend’s Pronis has a website. Sign in there to connect this computer.';
    for (const door of ['https://box.tail1234.ts.net', 'https://friend.example:18710']) {
      expect(await friendSource(door, async () => { throw new Error(msg); })).toEqual({ problem: msg });
    }
  });

  it('stages the door source through the one persist path, with the door flag', async () => {
    const persist = vi.fn(async () => {});
    const start = vi.fn(async () => {});
    const result = await friendSource('https://friend-box.example:18710', async () => 'm');
    await persistAndStartInferenceSource('source' in result ? result.source : ({} as InferenceSourceSubmission), persist, start);
    expect(persist).toHaveBeenCalledWith(expect.objectContaining({ door: true, kind: 'custom' }));
    expect(start).toHaveBeenCalled();
  });
});
