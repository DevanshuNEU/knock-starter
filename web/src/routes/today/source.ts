import { createContext, useContext } from 'react';
import { newRequestId, usePageClient, type OutreachClient } from '@/api';
import { getJson, sendJson, type Ok } from '@/api/http/api';
import { createTransport } from '@/api/http/transport';
import { holdsOf } from './holds';

export type JobSources = Ok<'/api/health/job-sources', 'get'>;
export type OutSource = JobSources['failing'][number];
export type SavedInterview = Ok<'/api/interviews/details', 'get'>[number];
export type PrepFile = Ok<'/api/interviews/prep/{slug}', 'get'>[number];
export type ApplyTodayView = Ok<'/api/jobs/apply-today', 'get'>;
export type ApplyRow = ApplyTodayView['rows'][number];
export type CallsView = Ok<'/api/interviews/calls', 'get'>;
export type CallRow = CallsView['new'][number];
export type CallChangeRow = CallsView['changes'][number];
export type HoldZone = Ok<'/api/holds', 'get'>;
export type CallAction = 'keep' | 'dismiss';
export type EVerifyAnswer = 'enrolled' | 'not_enrolled';

/**
 * The reads Today needs that no view of `OutreachClient` carries: the saved interview details, a company's prep
 * folder, the job sources out more than a day, the Apply today list, the calls Knock read from his mail and the hold zone; and his
 * one write here, Keep or Not a call. Live, they are the API's own. On sample data the fixture has no interview this
 * month, no source out and no new call, so those cards show their empty lines; Apply today is made from the
 * sample's job list (`sampleApply`) and the hold zone from the sample Outbox (`holdsOf`).
 */
export interface TodaySource {
  interviewDetails(): Promise<SavedInterview[]>;
  prepFiles(folder: string): Promise<PrepFile[]>;
  jobSources(): Promise<JobSources>;
  applyToday(): Promise<ApplyTodayView>;
  /** Optional so a test source may leave them out: Today then shows no new call and no held email. */
  calls?(): Promise<CallsView>;
  holds?(): Promise<HoldZone>;
  decideCall?(callId: number, action: CallAction, revision: number): Promise<void>;
  /** His answer after Check E-Verify on Apply today (job plan step 7). */
  recordEverify?(companyId: number, value: EVerifyAnswer): Promise<void>;
  /** His Keep or Not right on a call his mail cancelled or moved. */
  decideCallChange?(changeId: number, action: CallAction, revision: number): Promise<void>;
}

const transport = createTransport();

const live: TodaySource = {
  interviewDetails: () => getJson(transport, '/api/interviews/details'),
  prepFiles: (folder) => getJson(transport, '/api/interviews/prep/{slug}', { params: { slug: folder } }),
  jobSources: () => getJson(transport, '/api/health/job-sources'),
  applyToday: () => getJson(transport, '/api/jobs/apply-today'),
  calls: () => getJson(transport, '/api/interviews/calls'),
  holds: () => getJson(transport, '/api/holds'),
  decideCall: (callId, action, revision) =>
    sendJson(transport, 'post', '/api/interviews/calls/{call_id}', { action, revision }, { requestId: newRequestId() }, { params: { call_id: callId } })
      .then(() => undefined),
  recordEverify: (companyId, value) =>
    sendJson(transport, 'post', '/api/companies/{company_id}/everify', { value }, { requestId: newRequestId() }, { params: { company_id: companyId } })
      .then(() => undefined),
  decideCallChange: (changeId, action, revision) =>
    sendJson(transport, 'post', '/api/interviews/call-changes/{change_id}', { action, revision }, { requestId: newRequestId() }, { params: { change_id: changeId } })
      .then(() => undefined),
};

/**
 * Apply today on sample data: the sample's Your level jobs of the last 7 days (the fixture has few in 48 hours), big
 * first, then E-Verify or H-1B, as the API ranks them, so the card and its layout can be seen without the API.
 */
async function sampleApply(client: OutreachClient): Promise<ApplyTodayView> {
  const page = await client.jobs({ view: 'your_level', window: '7', size: 'any', notContacted: false, q: '', limit: 50 });
  const people = (n: number) => `${n.toLocaleString('en-US')} ${n === 1 ? 'person' : 'people'}`;
  const ranked = page.rows.filter((r) => r.listAt !== null).map((r) => {
    const h1b = r.h1b && !r.h1b.label.startsWith('No ') ? r.h1b.label.replace(/^H-1B ([\d,]+).*$/, '$1 H-1B approvals') : null;
    const [place, rank, fact]: [number, ApplyRow['rank'], string] = r.big ? [0, 'big', r.size ? `Big company, ${people(r.size)}` : 'Big company, size not known']
      : r.everify ? [1, 'everify', 'E-Verify enrolled'] : h1b ? [1, 'h1b', h1b] : [2, 'other', r.size ? people(r.size) : 'Size not known'];
    const timeKind: ApplyRow['timeKind'] = r.postedAt !== null ? (r.postedAt === r.listAt ? 'posted' : 'found') : r.listAt === r.firstSeenAt ? 'found' : 'date';
    return { place, row: { postingId: r.postingId, title: r.title, url: r.url, companyId: r.companyId, companyName: r.companyName, listAt: r.listAt!, timeKind, rank, fact, everify: r.everify ? ('enrolled' as const) : null, freehireSeenAt: r.freehireSeenAt } };
  });
  ranked.sort((a, b) => a.place - b.place || b.row.listAt.localeCompare(a.row.listAt) || a.row.postingId - b.row.postingId);
  return { asOf: page.asOf, rows: ranked.map((x) => x.row), appliedToday: 0, target: 5, h1bKnown: true };
}

const sample = (client: OutreachClient): TodaySource => ({
  interviewDetails: async () => [],
  prepFiles: async () => [],
  jobSources: async () => ({ asOf: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), windowDays: 30, failing: [], off: [], gates: [], comebacks: [] }),
  applyToday: () => sampleApply(client),
  calls: async () => ({ new: [], ahead: [], changes: [] }),
  holds: () => client.outbox().then((v) => holdsOf(v.items)),
  decideCall: async () => undefined,
  recordEverify: async () => undefined,
  decideCallChange: async () => undefined,
});

export const sourceFor = (client: OutreachClient): TodaySource => (client.source === 'live' ? live : sample(client));

/** Tests hand Today their own reads; the app uses the live API's, or none on sample data. */
export const TodaySourceContext = createContext<TodaySource | null>(null);

export function useTodaySource(): TodaySource {
  const client = usePageClient('today');
  return useContext(TodaySourceContext) ?? sourceFor(client);
}
