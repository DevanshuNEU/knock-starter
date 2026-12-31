import type { OutboxItem } from '@/api';
import { heldApprovals } from '../outbox/outbox-patches';
import type { HoldZone } from './source';

/**
 * The hold zone from Outbox rows, for sample data (live, `GET /api/holds` is the rule): an approved email held by a
 * reply is back on his list while a reply at its company waits on him, and parked otherwise.
 */
export function holdsOf(items: OutboxItem[]): HoldZone {
  const waiting = new Set(items.filter((i) => i.group === 'replied').map((i) => i.company.id));
  const by = new Map<number, { companyId: number; name: string; emails: number; back: boolean }>();
  for (const i of heldApprovals(items)) {
    const row = by.get(i.company.id) ?? { companyId: i.company.id, name: i.company.name, emails: 0, back: waiting.has(i.company.id) };
    row.emails += 1;
    by.set(i.company.id, row);
  }
  const group = (back: boolean) => {
    const companies = [...by.values()].filter((r) => r.back === back).map(({ companyId, name, emails }) => ({ companyId, name, emails }));
    return { emails: companies.reduce((n, c) => n + c.emails, 0), companies };
  };
  return { parked: group(false), back: group(true) };
}
