export interface SurfaceSlot {
  id: string;
  title: string;
  zone: 'dock' | 'cockpit';
  tab: string;
  order: number;
  /** false ⇒ never removable, whatever a layout file says */
  optional: boolean;
}

/**
 * The hardcoded slot registry. Layer 1 reads it as a constant; a later
 * layout file (ui.json) merges over it — reorder, retitle, move, hide
 * optional — and nothing else.
 */
export const SLOTS: SurfaceSlot[] = [
  { id: 'cockpit-overview', title: 'Overview', zone: 'cockpit', tab: 'overview', order: 0, optional: false },
  { id: 'cockpit-activity', title: 'Activity', zone: 'cockpit', tab: 'activity', order: 1, optional: true },
  { id: 'cockpit-approvals', title: 'Approvals', zone: 'cockpit', tab: 'approvals', order: 2, optional: true },
  { id: 'cockpit-senses', title: 'Senses', zone: 'cockpit', tab: 'senses', order: 3, optional: true },
  { id: 'cockpit-replay', title: 'Replay', zone: 'cockpit', tab: 'replay', order: 4, optional: true },
  { id: 'dock-now', title: 'Now', zone: 'dock', tab: 'now', order: 0, optional: true },
  { id: 'dock-approvals', title: 'Approvals', zone: 'dock', tab: 'approvals', order: 1, optional: true },
  { id: 'dock-system', title: 'System', zone: 'dock', tab: 'system', order: 2, optional: true },
];

export function slotsIn(zone: SurfaceSlot['zone'], slots: SurfaceSlot[] = SLOTS): SurfaceSlot[] {
  return slots.filter((s) => s.zone === zone).sort((a, b) => a.order - b.order);
}
