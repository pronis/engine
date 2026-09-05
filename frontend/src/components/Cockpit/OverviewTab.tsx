import { useEffect, useState } from 'react';
import { useSourceRegistry } from '../../lib/sources';
import { SourceChip, SurfaceFrame } from '../SurfaceFrame';
import { EnergyDashboard } from '../Dashboard/EnergyDashboard';
import { CostComparison } from '../Dashboard/CostComparison';
import { TraceDebugger } from '../Dashboard/TraceDebugger';

/** The durable form of energy, cost and impairment: every source, then the charts the old /dashboard carried. */
export function OverviewTab() {
  const statuses = useSourceRegistry();
  const [now, setNow] = useState(() => Date.now());

  // Downtime on the chips ticks even when no source changes.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="flex flex-col gap-4">
      <section
        data-impairment-strip
        className="flex flex-col gap-2 rounded-xl p-4"
        style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
      >
        <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>
          Sources
        </h2>
        <div className="flex flex-wrap items-center gap-2">
          {statuses.map((s) => (
            <SourceChip key={s.id} status={s} now={now} />
          ))}
        </div>
      </section>

      <SurfaceFrame source="savings" title="Energy and cost" empty="A chat turn through the local model puts power draw, token throughput and cost savings here.">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <EnergyDashboard />
          <CostComparison />
        </div>
      </SurfaceFrame>

      <SurfaceFrame source="api" title="Traces" empty="A chat turn puts its trace here.">
        <TraceDebugger />
      </SurfaceFrame>
    </div>
  );
}
