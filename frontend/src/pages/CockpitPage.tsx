import { CockpitTabs } from '../components/Cockpit/CockpitTabs';

/** The record: the durable, scrollable form of everything the dock shows live. */
export function CockpitPage() {
  return (
    <div className="flex-1 overflow-y-auto px-6 py-10">
      <div className="max-w-5xl mx-auto">
        <header className="mb-6">
          <h1 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>
            Cockpit
          </h1>
          <p className="text-sm mt-2 max-w-2xl" style={{ color: 'var(--color-text-secondary)' }}>
            What happened: runs, approvals, energy, senses and replay, each saying plainly when its source is missing.
          </p>
        </header>
        <CockpitTabs />
      </div>
    </div>
  );
}
