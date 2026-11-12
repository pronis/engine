import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Download, FileText } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { fileName, saveFile, type Saved } from '../../lib/save-file';

// The names the engine's document route serves; anything else is never requested.
const DOCUMENT_NAME = /^[0-9a-f]{32}$/;

export type DocumentFormat = 'docx' | 'pdf' | 'md';

const FORMATS: { format: DocumentFormat; label: string }[] = [
  { format: 'docx', label: 'Save as Word' },
  { format: 'pdf', label: 'Save as PDF' },
  { format: 'md', label: 'Save as Markdown' },
];

/** The document in one format, rendered by the engine from the Markdown the model wrote. */
export async function fetchDocument(name: string, format: DocumentFormat): Promise<Response> {
  if (!DOCUMENT_NAME.test(name)) throw new Error('bad document name');
  const res = await apiFetch(`/v1/documents/${name}?format=${format}`);
  if (!res.ok) throw new Error(`document ${res.status}`);
  return res;
}

function savedLabel(label: string, saved: Saved | undefined): string {
  if (saved === undefined || saved === 'cancelled') return label;
  if (saved === 'downloads') return 'Saved to Downloads';
  return saved ? 'Saved' : 'Could not save';
}

export function DocumentCardView({
  title,
  markdown,
  failed,
  saved,
  onSave,
}: {
  title: string;
  markdown: string | null;
  failed: boolean;
  saved: Partial<Record<DocumentFormat, Saved>>;
  onSave: (format: DocumentFormat) => void;
}) {
  return (
    <div className="mt-1 rounded-lg" style={{ border: '1px solid var(--color-border)', background: 'var(--color-bg-secondary)' }}>
      <div className="flex items-center gap-2 px-3 py-2 text-sm font-medium" style={{ color: 'var(--color-text)' }}>
        <FileText size={14} />
        <span className="min-w-0 break-words">{title}</span>
      </div>
      {failed ? (
        <div className="px-3 pb-3 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>The document is no longer available.</div>
      ) : markdown === null ? (
        <div className="px-3 pb-3 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading the document…</div>
      ) : (
        <>
          <div className="prose max-w-none px-3 text-sm overflow-auto" style={{ maxHeight: 320, background: 'var(--color-bg)' }}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{markdown}</ReactMarkdown>
          </div>
          <div className="flex flex-wrap gap-2 px-3 py-2">
            {FORMATS.map(({ format, label }) => (
              <button
                key={format}
                type="button"
                data-save-document={format}
                onClick={() => onSave(format)}
                className="flex items-center gap-1 text-xs px-2 py-1 rounded-md cursor-pointer"
                style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-tertiary)' }}
              >
                <Download size={12} />
                {savedLabel(label, saved[format])}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

/** A document the assistant made (`document_write`): its text, and a save button per format. */
export function DocumentCard({ name, title }: { name: string; title: string }) {
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [saved, setSaved] = useState<Partial<Record<DocumentFormat, Saved>>>({});
  useEffect(() => {
    let live = true;
    fetchDocument(name, 'md').then((r) => r.text()).then(
      (text) => live && setMarkdown(text),
      () => live && setFailed(true),
    );
    return () => { live = false; };
  }, [name]);
  const onSave = async (format: DocumentFormat) => {
    let result: Saved;
    try {
      const blob = await (await fetchDocument(name, format)).blob();
      result = await saveFile(blob, fileName(title, format));
    } catch {
      result = null;
    }
    setSaved((s) => ({ ...s, [format]: result }));
  };
  return <DocumentCardView title={title} markdown={markdown} failed={failed} saved={saved} onSave={(f) => { void onSave(f); }} />;
}
