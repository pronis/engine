import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { XRayFooter } from './XRayFooter';

const NAME = 'NVIDIA-Nemotron-3-Nano-4B-UD-Q4_K_XL';

describe('XRayFooter model', () => {
  it('shows the backend model name instead of the alias', () => {
    const html = renderToStaticMarkup(
      <XRayFooter telemetry={{ engine: 'lmstudio', model_id: 'local', model_name: NAME }} />,
    );
    expect(html).toContain('lmstudio - Nemotron-4B');
    expect(html).not.toContain('- local');
    expect(html).not.toContain('Q4_K_XL');
  });

  it('falls back to model_id without a name', () => {
    const html = renderToStaticMarkup(
      <XRayFooter telemetry={{ engine: 'lmstudio', model_id: 'local' }} />,
    );
    expect(html).toContain('lmstudio - local');
  });
});

describe('XRayFooter deep research', () => {
  it('labels the mode and names the model', () => {
    const html = renderToStaticMarkup(
      <XRayFooter isResearch telemetry={{ engine: 'lmstudio', model_id: 'local', model_name: NAME }} />,
    );
    expect(html).toContain('Deep Research · Nemotron-4B');
  });

  it('is just the mode when no model is known', () => {
    const html = renderToStaticMarkup(<XRayFooter isResearch telemetry={{ total_ms: 1500 }} />);
    expect(html).toContain('Deep Research - 1.5s');
  });
});
