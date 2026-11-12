import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', () => ({ apiFetch: vi.fn() }));

import { apiFetch } from '../../lib/api';
import { ToolCallCard } from './ToolCallCard';
import { DocumentCardView, fetchDocument } from './DocumentCard';

const NAME = 'a'.repeat(32);

afterEach(() => vi.restoreAllMocks());

describe('document card', () => {
  it('asks the engine for the format it saves, by the name the tool gave', async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response('# Hi', { status: 200 }));
    expect(await (await fetchDocument(NAME, 'pdf')).text()).toBe('# Hi');
    expect(apiFetch).toHaveBeenCalledWith(`/v1/documents/${NAME}?format=pdf`);
  });

  it('never requests a name the route would not serve, and a gone file is an error', async () => {
    vi.mocked(apiFetch).mockClear();
    await expect(fetchDocument('../config', 'md')).rejects.toThrow();
    expect(apiFetch).not.toHaveBeenCalled();
    vi.mocked(apiFetch).mockResolvedValue(new Response('', { status: 404 }));
    await expect(fetchDocument(NAME, 'docx')).rejects.toThrow('document 404');
  });

  it('shows the title, the document as Markdown, and the three save buttons', () => {
    const html = renderToStaticMarkup(
      <DocumentCardView title="Lettre" markdown={'# Objet\n\n**Madame**, merci.'} failed={false} saved={{}} onSave={() => {}} />,
    );
    expect(html).toContain('Lettre');
    expect(html).toContain('<h1>Objet</h1>');
    expect(html).toContain('<strong>Madame</strong>');
    for (const label of ['Save as Word', 'Save as PDF', 'Save as Markdown']) expect(html).toContain(label);
  });

  it('says when the document is gone, and what each save did', () => {
    expect(renderToStaticMarkup(
      <DocumentCardView title="T" markdown={null} failed saved={{}} onSave={() => {}} />,
    )).toContain('no longer available');
    expect(renderToStaticMarkup(
      <DocumentCardView title="T" markdown={null} failed={false} saved={{}} onSave={() => {}} />,
    )).toContain('Loading');
    const html = renderToStaticMarkup(
      <DocumentCardView title="T" markdown="x" failed={false} saved={{ docx: 'downloads', pdf: null }} onSave={() => {}} />,
    );
    expect(html).toContain('Saved to Downloads');
    expect(html).toContain('Could not save');
    expect(html).toContain('Save as Markdown');
  });

  it('a tool call that made a document shows its card', () => {
    const html = renderToStaticMarkup(
      <ToolCallCard toolCall={{ id: '1', tool: 'document_write', arguments: '{}', status: 'success', document: NAME, title: 'Plan' }} />,
    );
    expect(html).toContain('Plan');
    expect(html).toContain('Loading the document');
  });
});
