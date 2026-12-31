import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { QueryClient } from '@tanstack/react-query';
import type { JobRunSummary, OutboxItem } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import TodayPage, { Board } from './index';
import { firstLine, headline, interviewsOf, isIdle, loadToday, pausedRows, prepOf, quoteOf, repliesOf, sourceRows, stripOf, type TodayData } from './data';
import { holdsOf } from './holds';
import { TodaySourceContext, type CallRow, type JobSources, type TodaySource } from './source';

const AS_OF = '2026-12-20T15:00:00Z';

// The Broken card counts down from the real clock, so the clock stands at the answers' own time.
beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'], now: Date.parse(AS_OF) }); });
afterEach(() => { vi.useRealTimers(); });

function job(over: Partial<JobRunSummary> = {}): JobRunSummary {
  return { job: 'sender', startedAt: '2026-12-20T14:58:00Z', finishedAt: '2026-12-20T14:58:09Z', status: 'ok', error: '', counts: [], expectedNextAt: null, late: false, ...over };
}

function empty(): TodayData {
  return {
    asOf: AS_OF, replies: [], imports: [], interviews: [], olderInterviews: 0,
    calls: { weekStart: '2026-12-14', weekEnd: '2026-12-20', week: 0, allTime: 0, channels: [
      { channel: 'inbound', label: 'Inbound', week: 0, allTime: 0 }, { channel: 'note_or_referral', label: 'Note or referral', week: 0, allTime: 0 },
      { channel: 'application', label: 'Application', week: 0, allTime: 0 }, { channel: 'cold_email', label: 'Cold email', week: 0, allTime: 0 },
    ] },
    newCalls: [],
    drafts: { ready: 0, pass: 0, warn: 0, blocked: 0, total: 0, first: null },
    holds: { back: { emails: 0, companies: 0 }, parked: { emails: 0, companies: 0 } }, needsHoldEmail: 0, sites: NONE, jobs: [job()],
  };
}

const CALL: CallRow = {
  callId: 3, companyId: 9, companyName: 'Northwind Books', callAt: '2026-12-28T16:30:00Z', callOn: '2026-12-28', when: 'Mon Dec 28 11:30am',
  minutes: 20, channel: 'application', channelLabel: 'Application', stage: 'first_call', stageLabel: 'First call', signal: 'calendar_booked',
  signalLabel: 'Booked call', revision: 1,
};

const NONE: JobSources = { asOf: AS_OF, windowDays: 30, failing: [], off: [], gates: [], comebacks: [] };
// Two Workday data centers refusing Knock, iCIMS switched off in an outage, a dead Ashby address, and SmartRecruiters off
// on purpose.
const SOURCES: JobSources = {
  asOf: AS_OF, windowDays: 30,
  failing: [
    { kind: 'refused', ats: 'workday', site: 'wd5.myworkdayjobs.com', next: 'daily', boards: 2, outSince: '2026-10-26T13:50:22Z', failingSince: '2026-10-26T13:50:22Z', fittingPerMonth: 40, until: null, nextTryAt: '2026-12-21T10:38:00Z',
      companies: [{ companyId: 42, company: 'Example Co' }, { companyId: 43, company: 'Second Co' }] },
    { kind: 'off', ats: 'icims', site: 'icims', next: 'off_until_answers', boards: 3, outSince: '2026-12-17T12:02:25Z', failingSince: '2026-12-17T12:02:25Z', fittingPerMonth: 29, until: null, nextTryAt: null,
      companies: [{ companyId: 44, company: 'Third Co' }] },
    { kind: 'refused', ats: 'workday', site: 'wd1.myworkdayjobs.com', next: 'daily', boards: 1, outSince: '2026-11-20T00:00:00Z', failingSince: '2026-11-20T00:00:00Z', fittingPerMonth: 10, until: null, nextTryAt: null,
      companies: [{ companyId: 45, company: 'Fourth Co' }] },
    { kind: 'dead', ats: 'ashby', site: 'ashby', next: 'new_address', boards: 1, outSince: '2026-12-18T00:00:00Z', failingSince: '2026-12-18T00:00:00Z', fittingPerMonth: 0, until: null, nextTryAt: null,
      companies: [{ companyId: 46, company: 'Fifth Co' }] },
  ],
  off: [{ site: 'smartrecruiters', reason: 'robots.txt allows only one bot', boards: 63 }],
  gates: [], comebacks: [],
};

function full(): TodayData {
  return {
    ...empty(),
    replies: [
      { touchId: 11, company: 'Agave', role: 'Recruiter', at: '2026-12-08T17:22:56Z', quote: 'Thank you for your interest in Agave…', holds: 0 },
      { touchId: 12, company: 'Acme', role: 'Recruiter', at: '2026-12-08T21:05:12Z', quote: 'The role is currently frozen…', holds: 11 },
    ],
    imports: [
      { touchId: 1, revision: 3, repliedAt: '2026-05-12T12:00:00Z' },
      { touchId: 2, revision: 1, repliedAt: '2026-09-02T12:00:00Z' },
    ],
    interviews: [
      { companyId: 7, name: 'Corvia', folder: 'corvia', since: '2026-12-18T23:55:42Z', round: null, nextOn: null, nextAt: null },
      { companyId: 8, name: 'Ringwell', folder: 'ringwell', since: '2026-12-09T15:00:00Z', round: 'Onsite', nextOn: '2026-12-22', nextAt: null },
    ],
    olderInterviews: 20,
    calls: { weekStart: '2026-12-14', weekEnd: '2026-12-20', week: 2, allTime: 12, channels: [
      { channel: 'inbound', label: 'Inbound', week: 2, allTime: 5 }, { channel: 'note_or_referral', label: 'Note or referral', week: 0, allTime: 4 },
      { channel: 'application', label: 'Application', week: 0, allTime: 2 }, { channel: 'cold_email', label: 'Cold email', week: 0, allTime: 0 },
      { channel: 'not_recorded', label: 'Channel not recorded', week: 0, allTime: 1 },
    ] },
    drafts: { ready: 254, pass: 242, warn: 12, blocked: 3, total: 257, first: 501 },
    holds: { back: { emails: 11, companies: 1 }, parked: { emails: 25, companies: 4 } },
    needsHoldEmail: 47,
    sites: SOURCES,
    jobs: [job(), job({ job: 'read_postings', status: 'partial' })],
  };
}

function source(over: Partial<TodaySource> = {}): TodaySource {
  return {
    interviewDetails: async () => [], prepFiles: async () => [], jobSources: async () => NONE,
    applyToday: async () => ({ asOf: AS_OF, rows: [], appliedToday: 0, target: 5, h1bKnown: true }), ...over,
  };
}

function board(data: TodayData, opts: { src?: TodaySource; client?: FixtureClient } = {}) {
  return renderWithApp(
    <TodaySourceContext.Provider value={opts.src ?? source()}>
      <Board data={data} />
    </TodaySourceContext.Provider>,
    { route: '/', client: opts.client },
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('the words', () => {
  it('quotes the line after the greeting: a mid-length first sentence alone, else cut on a word near 100', () => {
    expect(firstLine('Hi there,\n\nThank you for writing.')).toBe('Thank you for writing.');
    expect(firstLine('Hello again, I checked in on this requisition.')).toBe('I checked in on this requisition.');
    expect(quoteOf('I checked in on this requisition, and the role is currently frozen. There could be more.')).toBe('I checked in on this requisition, and the role is currently frozen…');
    const long = 'Thank you for your interest in Agave. We review every application that comes through our careers page, and more...';
    expect(quoteOf(long)).toBe('Thank you for your interest in Agave. We review every application that comes through our careers…');
    expect(quoteOf('Sounds good.')).toBe('Sounds good.');
  });

  it('answers in one sentence: replies first, then what failed, then the interview dates', () => {
    expect(headline(full())).toEqual({ strong: '2 replies are waiting on you.', rest: '4 job sources are failing, and the next interview is Ringwell on Dec 22.' });
    const calm = { ...full(), sites: NONE, interviews: full().interviews!.map((c) => ({ ...c, nextOn: null })) };
    expect(headline(calm).rest).toBe('No interview has a date yet, and every job source read in the last day.');
    expect(headline(empty())).toEqual({ strong: 'Nothing waits on you.', rest: 'No reply, no interview date, no draft to approve, and every job source read in the last day.' });
    expect(headline({ ...empty(), drafts: { ...full().drafts } }).strong).toBe('No reply is waiting on you.');
  });

  it('counts the strip with one line each', () => {
    const s = stripOf(full());
    expect(s.reply).toEqual({ n: 2, label: 'replies waiting', sub: 'Agave and Acme, both Dec 8' });
    expect(s.iv.sub).toBe('Next is Ringwell on Dec 22');
    expect(s.draft).toEqual({ n: 254, label: 'drafts to approve', sub: '242 pass, 12 warn, 3 blocked' });
    expect(s.site).toMatchObject({ n: 4, label: 'job sources failing', sub: '79 fitting jobs a month hidden', area: 'bad' });
    expect(stripOf(empty()).site).toMatchObject({ n: 0, sub: 'Every job ran cleanly', area: 'calm' });
  });
});

describe('the data, from the Outbox and Done', () => {
  const db = buildFixture();
  const items = db.outbox.items;

  it('lists the Replied group oldest first, with the newest reply and the approved emails it holds', () => {
    const reply = items.find((i) => i.group === 'replied')!;
    const held: OutboxItem = { ...items.find((i) => i.group === 'approved')!, company: { ...reply.company, heldByTouchId: reply.touchId } };
    const rows = repliesOf([...items, held], new Map([[reply.touchId, { at: '2026-11-10T14:00:00Z', text: 'Hi there,\nHappy to chat.' }]]));
    expect(rows.map((r) => r.touchId)).toEqual(items.filter((i) => i.group === 'replied').map((i) => i.touchId));
    expect(rows[0]).toMatchObject({ at: '2026-11-10T14:00:00Z', quote: 'Happy to chat.', holds: 1 });
  });

  it('on sample data, parks held emails unless a reply at their company waits on him', () => {
    const approved = items.filter((i) => i.group === 'approved').slice(0, 3);
    const waiting = items.find((i) => i.group === 'replied')!;
    const held = approved.map((i, n) => ({ ...i, company: { ...i.company, id: n === 0 ? waiting.company.id : 901, name: n === 0 ? waiting.company.name : 'Parked Co', heldByTouchId: n === 0 ? waiting.touchId : 777 } }));
    const zone = holdsOf([waiting, ...held]);
    expect([zone.back.emails, zone.parked.emails, zone.parked.companies]).toEqual([1, 2, [{ companyId: 901, name: 'Parked Co', emails: 2 }]]);
  });

  it('puts a company with a kept call or a recorded first call ahead on the list, with that date', () => {
    const co = (id: number, name: string) => ({ id, name, status: 'candidate' as const, pausedAt: null, heldByTouchId: null, held: false, heldByReply: null });
    const interview = (firstCallOn: string | null) => ({ channel: 'application' as const, channelLabel: 'Application', stage: 'first_call' as const, stageLabel: 'First call', outcome: '', firstCallOn });
    const done = { ...db.done, companies: [
      { ...db.done.companies[0]!, company: co(4, 'Quillmark'), closedAt: null, outcome: 'interview' as const, interview: interview(null) },
      { ...db.done.companies[0]!, company: co(5, 'Northwind'), closedAt: null, outcome: 'interview' as const, interview: interview('2026-12-22') },
      { ...db.done.companies[0]!, company: co(6, 'Old Co'), closedAt: null, outcome: 'interview' as const, interview: interview('2026-11-02') },
    ] };
    const kept: CallRow = { ...CALL, companyId: 4, companyName: 'Quillmark' };
    const { rows, older } = interviewsOf(done, [], AS_OF, [kept]);
    expect(rows.map((r) => [r.name, r.since, r.nextOn, r.nextAt])).toEqual([['Northwind', null, '2026-12-22', null], ['Quillmark', null, '2026-12-28', '2026-12-28T16:30:00Z']]);
    expect(older).toBe(1);
    const data = { ...empty(), interviews: rows };
    expect(headline(data).rest).toBe('The next interview is Northwind on Dec 22, and every job source read in the last day.');
  });

  it('parked emails wait on nobody, a new call does', () => {
    expect(isIdle({ ...empty(), holds: { back: { emails: 0, companies: 0 }, parked: { emails: 36, companies: 5 } } })).toBe(true);
    expect(isIdle({ ...empty(), newCalls: [CALL] })).toBe(false);
    expect(stripOf({ ...empty(), newCalls: [CALL] }).iv.sub).toBe('1 new call to confirm');
  });

  it('keeps this month’s interviews with their saved folder and date, a call ahead first, and counts the rest', () => {
    const co = (id: number, name: string) => ({ id, name, status: 'closed' as const, pausedAt: null, heldByTouchId: null, held: false, heldByReply: null });
    const done = { ...db.done, companies: [
      { ...db.done.companies[0]!, company: co(1, 'Zeta'), closedAt: '2026-12-18T20:00:00Z' },
      { ...db.done.companies[0]!, company: co(2, 'Alpha Labs'), closedAt: '2026-12-18T23:00:00Z' },
      { ...db.done.companies[0]!, company: co(3, 'Old'), closedAt: '2026-11-30T12:00:00Z' },
    ] };
    const { rows, older } = interviewsOf(done, [{ companyId: 1, folder: 'zeta-ai', round: 'Final', nextOn: '2026-12-29' }], AS_OF);
    expect(rows.map((r) => [r.name, r.folder, r.nextOn])).toEqual([['Zeta', 'zeta-ai', '2026-12-29'], ['Alpha Labs', 'alpha-labs', null]]);
    expect(older).toBe(1);
  });

  it('counts a company his interview record holds but he never closed with the older entries, never this month', () => {
    const co = (id: number, name: string) => ({ id, name, status: 'candidate' as const, pausedAt: null, heldByTouchId: null, held: false, heldByReply: null });
    const recorded = { ...db.done.companies[0]!, company: co(4, 'Quillmark'), closedAt: null };
    const { rows, older } = interviewsOf({ ...db.done, companies: [recorded] }, [], AS_OF);
    expect([rows, older]).toEqual([[], 1]);
  });

  it('takes the first calls by channel from the Done view as they came', async () => {
    const data = await loadToday(new FixtureClient(), source());
    expect(data.calls).toEqual(buildFixture().done.metrics.calls);
  });

  it('names the prep files he reads, never a person, and counts the practice runs', () => {
    const at = (d: string) => `2026-12-${d}T15:00:00Z`;
    const prep = prepOf([
      { name: 'answers.md', modifiedAt: at('17') }, { name: 'brief.md', modifiedAt: at('17') }, { name: 'recruiter-chat-round.md', modifiedAt: at('16') },
      { name: 'engineer-round.md', modifiedAt: at('17') }, { name: 'notes.md', modifiedAt: at('10') },
      { name: 'dry-runs/a.md', modifiedAt: at('11') }, { name: 'dry-runs/b.md', modifiedAt: at('17') }, { name: 'sessions/1.md', modifiedAt: at('17') },
    ]);
    expect(prep.rows.map((r) => r.label)).toEqual(['Brief', 'Engineer round notes', 'Round notes', 'Practice answers']);
    expect([prep.runs, prep.lastRun]).toEqual([2, at('17')]);
  });

  it('loads from the sample client with the source answering, and keeps a failed source to its own card', async () => {
    const data = await loadToday(new FixtureClient(), source({ jobSources: () => Promise.reject(new Error('down')) }));
    expect(data.replies.length).toBe(buildFixture().outbox.items.filter((i) => i.group === 'replied').length);
    expect(data.sites).toBeNull();
    expect(data.interviews).toEqual([]);
  });
});

describe('the cards', () => {
  it('replies: one row each, the first button primary, the holds line, and Open reply goes to the Outbox', () => {
    board(full());
    const card = within(screen.getByRole('region', { name: 'Replies waiting on you' }));
    const open = card.getAllByRole('link', { name: /^Open reply from/ });
    expect(open.map((a) => a.getAttribute('href'))).toEqual(['/outbox/11', '/outbox/12']);
    expect(open[0]).toHaveAttribute('data-variant', 'default');
    expect(open[1]).toHaveAttribute('data-variant', 'outline');
    expect(card.getByText('“The role is currently frozen…”')).toBeVisible();
    expect(card.getByText('Holds 11 approved emails to Acme until you answer or close it.')).toBeVisible();
    expect(card.getByText('Dec 8, 12:22')).toBeVisible();
  });

  it('replies: old imports get one line and clear only on his click, each with its revision', async () => {
    const client = new FixtureClient();
    const clear = vi.spyOn(client, 'sortImport').mockResolvedValue(undefined);
    board(full(), { client });
    expect(screen.getByText('2 replies from May to September came in before Knock kept email, so none can open here.')).toBeVisible();
    expect(clear).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Clear 2 old replies' }));
    await waitFor(() => expect(clear).toHaveBeenCalledTimes(2));
    expect(clear.mock.calls.map((c) => c.slice(0, 3))).toEqual([[1, 'clear', 3], [2, 'clear', 1]]);
  });

  it('interviews: a column per company with its prep, Add date only without a date, and the older entries on Done', async () => {
    const prepFiles = vi.fn(async (folder: string) => folder === 'corvia'
      ? [{ name: 'brief.md', modifiedAt: '2026-12-17T15:00:00Z' }, { name: 'dry-runs/a.md', modifiedAt: '2026-12-17T15:00:00Z' }]
      : Promise.reject(new Error('not found')));
    board(full(), { src: source({ prepFiles }) });
    const card = within(screen.getByRole('region', { name: 'Interview prep' }));
    expect(card.getByRole('link', { name: 'Done page' })).toHaveAttribute('href', '/done');
    expect(card.getByText('20 older entries are on the', { exact: false })).toBeVisible();
    expect(card.getByText('Since Dec 18, no date set.')).toBeVisible();
    expect(card.getByText('Since Dec 9, Onsite, next Dec 22.')).toBeVisible();
    expect(card.getAllByRole('button', { name: /^Add a date for/ }).map((b) => b.getAttribute('aria-label'))).toEqual(['Add a date for Corvia']);
    const corvia = within(card.getByRole('list', { name: 'Corvia prep' }));
    expect(await corvia.findByText('Brief')).toBeVisible();
    expect(corvia.getByText('1 practice run')).toBeVisible();
    expect(await card.findByText('No prep folder yet')).toBeVisible();
    expect(card.getByRole('link', { name: 'Open Corvia prep' })).toHaveAttribute('href', expect.stringContaining('companies%2Fcorvia%2Fbrief.md'));
  });

  it('interviews: one row of first calls by channel, all time per channel, this week beside the ones that had one', () => {
    board(full());
    const row = within(screen.getByRole('group', { name: 'First calls by channel' }));
    expect(row.getByText('12 in all, 2 this week')).toBeVisible();
    const items = row.getAllByRole('listitem').map((li) => li.textContent);
    expect(items).toEqual(['Inbound 5, 2 this week', 'Note or referral 4', 'Application 2', 'Cold email 0', 'Channel not recorded 1']);
    expect(row.getAllByRole('listitem')[3]).toHaveClass('none');
  });

  it('interviews: no first calls says so in one line', () => {
    board(empty());
    expect(screen.getByText('No first calls recorded yet.')).toBeVisible();
    expect(screen.queryByRole('group', { name: 'First calls by channel' })).toBeNull();
  });

  it('interviews: Add date saves through the interview details write with the date he picks', async () => {
    const client = new FixtureClient();
    const save = vi.spyOn(client, 'saveInterviewDetails').mockResolvedValue(undefined);
    board(full(), { client });
    fireEvent.click(screen.getByRole('button', { name: 'Add a date for Corvia' }));
    fireEvent.change(await screen.findByLabelText('Date'), { target: { value: '2026-12-29' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save date' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith('corvia', { round: '', nextOn: '2026-12-29', skip: false }, expect.anything()));
  });

  it('drafts: the Outbox check counts, the review button, holds and Needs you links', () => {
    board(full());
    const card = within(screen.getByRole('region', { name: 'Drafts waiting for you' }));
    expect(card.getByText('254 of 257')).toBeVisible();
    expect(card.getByText('pass every check').previousSibling).toHaveTextContent('242');
    expect(card.getByText('have a warning').closest('li')).toHaveTextContent('12have a warning to read first');
    expect(card.getByText('are blocked').closest('li')).toHaveTextContent('3are blocked and stay for you to fix');
    expect(card.getByRole('link', { name: 'Review 254 drafts' })).toHaveAttribute('href', '/outbox/501');
    expect(card.getByText('11 approved emails are held at 1 company where someone wrote again.')).toBeVisible();
    expect(card.getByRole('link', { name: 'See holds' })).toHaveAttribute('href', '/outbox?holds=1');
    expect(card.getByText('Parked at 4 companies, they come back if anyone there writes again.')).toBeVisible();
    expect(card.getByRole('link', { name: 'See 25 parked emails' })).toHaveAttribute('href', '/outbox?holds=1');
    expect(card.getByText('47 items in Needs you hold up an email.')).toBeVisible();
    expect(card.getByRole('link', { name: 'Open Needs you' })).toHaveAttribute('href', '/needs-you');
  });

  it('interviews: a new call reads in one line, and Keep and Not a call save his choice', async () => {
    const decideCall = vi.fn(async () => undefined);
    board({ ...full(), newCalls: [CALL] }, { src: source({ decideCall }) });
    const list = within(screen.getByRole('list', { name: 'New calls from your mail' }));
    expect(list.getByText(/^New call:/)).toHaveTextContent('New call: Northwind Books, Mon Dec 28 11:30am');
    expect(list.getByText('Booked call, application, first call.')).toBeVisible();
    fireEvent.click(list.getByRole('button', { name: 'Keep the call with Northwind Books' }));
    await waitFor(() => expect(decideCall).toHaveBeenCalledWith(3, 'keep', 1));
    fireEvent.click(list.getByRole('button', { name: 'Northwind Books is not a call' }));
    await waitFor(() => expect(decideCall).toHaveBeenCalledWith(3, 'dismiss', 1));
  });

  it('interviews: a refused choice says why and how to go on', async () => {
    const decideCall = vi.fn(async () => { throw new Error('That call was already kept.'); });
    board({ ...full(), newCalls: [CALL] }, { src: source({ decideCall }) });
    fireEvent.click(screen.getByRole('button', { name: 'Keep the call with Northwind Books' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Knock could not save that: That call was already kept. Reload Today and choose again.');
  });

  it('broken: each source out a day, by what failed, with how long, what it hid and what happens next', () => {
    board(full());
    const card = screen.getByRole('region', { name: 'Broken' });
    expect(card).toHaveAttribute('data-area', 'bad');
    const rows = [...card.querySelectorAll('li.src')].map((li) => li.textContent);
    expect(rows).toEqual([
      'Sites refusing Knock50 fitting jobs a month3 boards on Workday (2 data centers), out up to 55 days. Next try in 19 hours 38 min, Mon Dec 21, 05:38.',
      'iCIMS switched off29 fitting jobs a month3 boards, out 3 days. Off until its servers answer.',
      'Board addresses goneNo fitting jobs before1 board on Ashby, out 2 days. Needs a new board address.',
    ]);
    expect(within(card).getByText(/^Jobs a month: the fitting jobs these boards listed in the 30 days before they went out\./)).toBeVisible();
    expect(within(card).getByText('Off on purpose: SmartRecruiters (63 boards).')).toBeVisible();
    expect(within(card).getByText('Every other job ran. 1 job stopped early and picks up next run.')).toBeVisible();
    fireEvent.click(within(card).getByRole('button', { name: 'See 7 boards out' }));
    expect(screen.getByRole('region', { name: 'Workday wd5, refusing Knock' })).toHaveTextContent('Workday wd5, refusing Knock, 2 boards');
    expect(screen.getByRole('link', { name: 'Second Co' })).toHaveAttribute('href', '/companies/43');
    fireEvent.click(within(card).getByText('Show all 2 jobs'));
    expect(within(card).getByText('Last runs')).toBeVisible();
  });

  it('broken: a careers site not answering waits days between tries, and a site whose robots.txt says no is off on purpose', () => {
    const sites: JobSources = { ...NONE, failing: [
      { kind: 'stopped', ats: 'careers_site', site: 'careers.cisco.com', next: 'retry_days', boards: 1, outSince: '2026-12-18T15:00:00Z', failingSince: '2026-12-18T15:00:00Z', fittingPerMonth: 0, until: null, nextTryAt: '2026-12-22T15:30:00Z', companies: [] },
    ], off: [{ site: 'smartrecruiters', reason: 'robots.txt allows only one bot', boards: 63 }, { site: 'jobs.sap.com', reason: 'robots.txt on jobs.sap.com does not allow /sitemap.xml', boards: 1 }] };
    board({ ...empty(), sites });
    const rows = [...screen.getByRole('region', { name: 'Broken' }).querySelectorAll('li.src')].map((li) => li.textContent);
    expect(rows).toEqual([
      'Sites not answeringNo fitting jobs before1 board on careers.cisco.com, out 2 days. Next try in 2 days, Tue Dec 22, 10:30.',
    ]);
    expect(screen.getByText('Off on purpose: SmartRecruiters (63 boards) and 1 careers site whose robots.txt says no.')).toBeVisible();
  });

  const waiting = (ats: string, site: string, extra: Partial<JobSources['failing'][number]>): JobSources['failing'][number] =>
    ({ kind: 'paused', ats, site, next: 'test', boards: 10, outSince: '2026-10-26T13:50:22Z', failingSince: '2026-10-26T13:50:22Z', fittingPerMonth: 0, until: '2027-01-06T00:00:00Z', nextTryAt: null, companies: [{ companyId: 47, company: 'Sixth Co' }], ...extra });
  const gate = (dc: string, state: JobSources['gates'][number]['state'], extra: Partial<JobSources['gates'][number]> = {}): JobSources['gates'][number] =>
    ({ dc, state, goodDays: 0, canaryDays: 3, until: null, boards: 10, tierA: 2, requestsWeek: 0, lastAt: null, lastGood: null, nextAt: null, jobsAt: null, opensAt: null, givesUpAt: null, ...extra });
  const CLOSED = { until: '2027-01-06T00:00:00Z', nextAt: '2027-01-06T00:00:00Z', jobsAt: '2027-01-06T01:00:00Z', opensAt: '2027-01-08T01:00:00Z' };
  const both = { ats: 'icims', names: ['AMD', 'Garmin'], failed: [], lastAt: null, backBy: null };
  const ICIMS: JobSources['comebacks'][number] = { ...both, state: 'waiting', nextAt: '2026-12-29T05:00:00Z' };
  const HOLD = [
    waiting('icims', 'icims', { next: 'vendor_back', boards: 48, fittingPerMonth: 21, until: '2026-12-29T05:00:00Z' }),
    waiting('workday', 'wd5.myworkdayjobs.com', { boards: 223, fittingPerMonth: 180 }),
    waiting('workday', 'wd1.myworkdayjobs.com', { boards: 245, fittingPerMonth: 113 }),
  ];

  it('broken: what waits for a date stands apart from what failed, with its date, and never counts as failing', () => {
    const dead = SOURCES.failing.filter((s) => s.kind === 'dead');
    const sites: JobSources = { ...SOURCES, failing: [...HOLD, ...dead], comebacks: [ICIMS], gates: [gate('wd5', 'closed', CLOSED), gate('wd1', 'closed', CLOSED)] };
    board({ ...full(), sites });
    const card = screen.getByRole('region', { name: 'Broken' });
    const hold = within(card).getByRole('list', { name: 'On hold until a date' });
    expect([...hold.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      'Workday test in 16 days 9 hours293 fitting jobs a monthTue Jan 5, 19:00. The first new roles could show around 20:00. After 3 good days, the 468 boards come back bit by bit from Thu Jan 7, 20:00.',
      'iCIMS test in 8 days 14 hours21 fitting jobs a monthTue Dec 29, 00:00, iCIMS\u2019s own estimate. Knock asks AMD and Garmin for one page each. If both answer, the 48 boards come back bit by bit over a day. If not, it tries again the next day.',
    ]);
    expect(card.querySelectorAll('li.src')).toHaveLength(3);
    expect(stripOf({ ...full(), sites }).site).toEqual({ n: 1, label: 'job source failing', sub: '314 fitting jobs a month on hold', area: 'bad' });
    expect(headline({ ...full(), sites }).rest).toMatch(/^1 job source is failing/);
    fireEvent.click(within(card).getByRole('button', { name: 'See 1 board out, 516 on hold' }));
    expect(screen.getByRole('region', { name: 'Workday wd5, on hold' })).toHaveTextContent('Sixth Co');
  });

  describe('the countdown', () => {
    const HELD = HOLD.filter((h) => h.ats === 'workday');
    const row = (gates: JobSources['gates'], now: string, failing = HELD) => {
      const { title, detail } = pausedRows({ ...NONE, failing, gates }, now)[0]!;
      return [title, detail];
    };
    const T = (day: number, time: string) => `2027-01-0${day}T${time}Z`;

    it('Workday: counts down, then says due now, never zero or a negative time', () => {
      const gates = [gate('wd5', 'closed', CLOSED), gate('wd1', 'closed', CLOSED)];
      expect(row(gates, T(5, '23:58:30'))[0]).toBe('Workday test in 1 min');
      expect(row(gates, T(5, '23:59:30'))[0]).toBe('Workday test in under a minute');
      for (const now of [T(6, '00:00:00'), T(6, '00:03:00')]) {
        expect(row(gates, now)[0]).toBe('Workday test is due now');
        expect(row(gates, now)[1]).toMatch(/^It starts on Knock\u2019s next run\. The first new roles could show around 20:00\./);
      }
      expect(row([gate('wd5', 'closed')], T(1, '00:00:00'))).toEqual(['Workday paused on purpose', '468 boards. No test is planned.']);
    });

    it('Workday: running between its two steps, then a good day with the next one', () => {
      const mid = { lastGood: true, nextAt: T(6, '01:00:00'), jobsAt: T(6, '01:00:00'), opensAt: T(8, '01:00:00') };
      expect(row([gate('wd5', 'canary', mid), gate('wd1', 'canary', mid)], T(6, '00:15:00'))).toEqual(['Workday test running now',
        'Next check in 45 min, Tue Jan 5, 20:00. The 468 boards can come back bit by bit from Thu Jan 7, 20:00.']);
      const good = { lastGood: true, goodDays: 1, nextAt: T(7, '00:00:00'), jobsAt: T(7, '01:00:00'), opensAt: T(8, '01:00:00') };
      expect(row([gate('wd5', 'canary', good)], T(6, '02:00:00'))).toEqual(['Workday test passed 1 of 3 days',
        'Next check in 22 hours, Wed Jan 6, 19:00. The 468 boards can come back bit by bit from Thu Jan 7, 20:00.']);
    });

    const SHUT = { lastGood: false, until: T(7, '00:00:00'), nextAt: T(7, '00:00:00'), jobsAt: T(7, '01:00:00'), opensAt: T(9, '01:00:00') };
    it('Workday: a failed test says so with the next try, and when no try is left', () => {
      expect(row([gate('wd5', 'shut', SHUT), gate('wd1', 'shut', SHUT)], T(6, '02:00:00'))).toEqual(['Workday test failed',
        'No server passed, next try in 22 hours, Wed Jan 6, 19:00. The 468 boards can come back bit by bit from Fri Jan 8, 20:00.']);
      expect(row([gate('wd5', 'shut', SHUT)], T(7, '00:02:00'))[1]).toMatch(/^No server passed, next try due now\./);
      expect(row([gate('wd5', 'shut', { lastGood: false, givesUpAt: '2027-01-21T00:00:00Z' })], '2027-01-16T02:00:00Z')).toEqual(['Workday test failed',
        'No server passed. Knock stops asking on Wed Jan 20, then job alerts carry them.']);
    });

    it('Workday: servers that differ are counted apart, and passed boards count down as they come back', () => {
      const good = { lastGood: true, goodDays: 1, nextAt: T(7, '00:00:00'), jobsAt: T(7, '01:00:00'), opensAt: T(8, '01:00:00') };
      expect(row([gate('wd5', 'canary', good), gate('wd1', 'shut', SHUT)], T(6, '02:00:00'))).toEqual(['Workday test passed 1 of 3 days',
        'Next check in 22 hours, Wed Jan 6, 19:00. 1 of 2 servers failed, next try in 22 hours, Wed Jan 6, 19:00. The 468 boards can come back bit by bit from Thu Jan 7, 20:00.']);
      expect(row([gate('wd5', 'open', { lastGood: true }), gate('wd1', 'given_up')], T(8, '02:00:00'))).toEqual(['Workday test passed on 1 of 2 servers',
        '468 boards still to come back, bit by bit, the ones with fitting jobs first. Knock gave up on 1 of 2 servers, job alerts carry them.']);
      expect(row([gate('wd5', 'open')], T(8, '02:00:00'))).toEqual(['Workday test passed', '468 boards still to come back, bit by bit, the ones with fitting jobs first.']);
    });

    it('iCIMS: counts down to its first test, then says what each try did and when the next one is', () => {
      const failing = HOLD.filter((h) => h.ats === 'icims');
      const at = (now: string, test: JobSources['comebacks'][number]) => {
        const { title, detail } = pausedRows({ ...NONE, failing, comebacks: [test] }, now)[0]!;
        return [title, detail];
      };
      expect(at('2026-12-29T05:01:00Z', { ...ICIMS, nextAt: '2026-12-29T05:01:00Z' })).toEqual(['iCIMS test is due now',
        'It starts on Knock\u2019s next run. Knock asks AMD and Garmin for one page each. If both answer, the 48 boards come back bit by bit over a day. If not, it tries again the next day.']);
      const failed: JobSources['comebacks'][number] = { ...both, state: 'failed', failed: ['AMD'], lastAt: '2026-12-29T05:10:00Z', nextAt: '2026-12-30T05:00:00Z' };
      expect(at('2026-12-29T10:00:00Z', failed)).toEqual(['iCIMS test failed',
        'AMD gave no job list. Next try in 19 hours, Wed Dec 30, 00:00. The 48 boards stay on hold until both answer.']);
      expect(at('2026-12-30T05:02:00Z', { ...failed, failed: ['AMD', 'Garmin'], nextAt: '2026-12-30T05:02:00Z' })[1])
        .toBe('AMD and Garmin gave no job list. The next try is due now. The 48 boards stay on hold until both answer.');
      const passed: JobSources['comebacks'][number] = { ...both, state: 'passed', lastAt: '2026-12-30T05:10:00Z', nextAt: null, backBy: '2026-12-31T05:10:00Z' };
      expect(at('2026-12-30T06:00:00Z', passed)).toEqual(['iCIMS test passed', '48 boards still to come back, bit by bit, the last by Thu Dec 31, 00:10.']);
      expect(at('2026-12-31T06:00:00Z', passed)[1]).toBe('48 boards still to come back, bit by bit, the last on Knock\u2019s next runs.');
    });

    it('a system down with no test of its own: whole days by its own estimate, and once its day comes, what is true then', () => {
      const icims = HOLD.filter((h) => h.ats === 'icims');
      expect(row([], '2026-12-28T15:00:00Z', icims)[0]).toBe('iCIMS may be back tomorrow');
      expect(row([], '2026-12-29T05:01:00Z', icims)[0]).toBe('Waiting for iCIMS');
      const off: JobSources = { ...NONE, asOf: '2026-12-30T15:00:00Z', failing: [{ ...icims[0]!, kind: 'off', next: 'off_until_answers' }] };
      expect(sourceRows(off, off.asOf)[0]!.next).toBe('iCIMS\u2019s own estimate was Tue Dec 29. Off until it is turned back on.');
    });

    it('a try that is due says so', () => {
      const stopped = SOURCES.failing.filter((s) => s.site === 'wd5.myworkdayjobs.com');
      expect(sourceRows({ ...NONE, failing: stopped }, '2026-12-21T10:38:00Z')[0]!.next).toBe('The next try is due now.');
    });

    it('moves on while the page stays open', () => {
      vi.useFakeTimers({ now: Date.parse(T(5, '23:58:30')) });
      board({ ...empty(), sites: { ...NONE, failing: HELD, gates: [gate('wd5', 'closed', CLOSED)] } });
      expect(screen.getByText('Workday test in 1 min')).toBeVisible();
      act(() => { vi.advanceTimersByTime(120_000); });
      expect(screen.getByText('Workday test is due now')).toBeVisible();
    });
  });

  it('broken: with only planned waits nothing is broken, and the card still shows them', () => {
    board({ ...empty(), sites: { ...NONE, failing: HOLD, comebacks: [ICIMS], gates: [gate('wd5', 'closed', CLOSED)] } });
    const card = screen.getByRole('region', { name: 'Nothing is broken' });
    expect(card).toHaveAttribute('data-area', 'calm');
    expect(within(card).getByText('iCIMS test in 8 days 14 hours')).toBeVisible();
    expect(within(card).getByText('Every other job source read in the last day.')).toBeVisible();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Nothing waits on you. No reply, no interview date, no draft to approve, and no job source is failing.');
    expect(within(card).getByRole('button', { name: 'See 516 boards on hold' })).toBeVisible();
  });

  it('broken: last read well days ago reads apart from failing for days', () => {
    const sites: JobSources = { ...NONE, failing: [
      { kind: 'dead', ats: 'lever', site: 'lever', next: 'new_address', boards: 1, outSince: '2026-12-15T12:00:00Z', failingSince: '2026-12-18T12:00:00Z', fittingPerMonth: 0, until: null, nextTryAt: null, companies: [] },
      { kind: 'refused', ats: 'ashby', site: 'ashby', next: 'daily', boards: 1, outSince: '2026-12-16T12:00:00Z', failingSince: '2026-12-20T09:00:00Z', fittingPerMonth: 0, until: null, nextTryAt: null, companies: [] },
    ] };
    board({ ...empty(), sites });
    const rows = [...screen.getByRole('region', { name: 'Broken' }).querySelectorAll('li.src')].map((li) => li.textContent);
    expect(rows).toEqual([
      'Sites refusing KnockNo fitting jobs before1 board on Ashby, last read well 4 days ago, failing under a day. Knock tries again once a day.',
      'Board addresses goneNo fitting jobs before1 board on Lever, last read well 5 days ago, failing 2 days. Needs a new board address.',
    ]);
  });

  it('broken: a job whose last run failed is broken even when every site reads', () => {
    board({ ...empty(), jobs: [job({ job: 'read_boards', status: 'failed', startedAt: '2026-12-20T12:00:00Z' }), job()] });
    const card = screen.getByRole('region', { name: 'Broken' });
    expect(within(card).getByText('Read boards', { selector: '.site' }).nextSibling).toHaveTextContent('failed Sun Dec 20, 07:00');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('No reply is waiting on you. 1 job failed its last run.');
  });
});

describe('the states', () => {
  it('empty: one line per card on how it fills, and the calm grey card', () => {
    board(empty());
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Nothing waits on you. No reply, no interview date, no draft to approve, and every job source read in the last day.');
    for (const line of [/^No reply waits on you\./, /^No interviews this month\./, /^No drafts to approve\./, /^Every job finished its last run\.$/]) expect(screen.getByText(line)).toBeVisible();
    expect(screen.getByRole('region', { name: 'Nothing is broken' })).toHaveAttribute('data-area', 'calm');
    expect(screen.getByText('Every job source read in the last day.')).toBeVisible();
  });

  it('partial: a read that failed says so in its own card and its count is left out', () => {
    board({ ...full(), sites: null, interviews: null, jobs: [job()] });
    expect(screen.getByRole('region', { name: 'Job sites not checked' })).toHaveAttribute('data-area', 'calm');
    expect(screen.getByText('Knock could not read the job sources’ status. Reload Today to try again.')).toBeVisible();
    expect(screen.getByText('Knock could not read the saved interview dates. Reload Today to try again.')).toBeVisible();
    const strip = within(screen.getByRole('navigation', { name: 'Today at a glance' }));
    expect(strip.getByRole('link', { name: /job sources failing/ })).toHaveTextContent(/^job sources failingCould not read their status$/);
    expect(strip.getByRole('link', { name: /interviewing/ })).toHaveTextContent(/^interviewingCould not read the dates$/);
  });

  it('long content: a long company name and a long quote stay in their row', () => {
    const name = 'Example Company With A Very Long Registered Name '.repeat(3).trim();
    board({ ...full(), replies: [{ ...full().replies[0]!, company: name, quote: 'word '.repeat(60).trim() }] });
    expect(screen.getByText(name, { selector: '.co' })).toBeVisible();
    expect(screen.getByRole('link', { name: `Open reply from ${name}` })).toBeVisible();
  });

  it('loading: the skeleton waits 250 ms and no count shows', () => {
    const client = new FixtureClient();
    vi.spyOn(client, 'outbox').mockReturnValue(new Promise(() => {}));
    renderWithApp(<TodaySourceContext.Provider value={source()}><TodayPage /></TodaySourceContext.Provider>, { client, route: '/' });
    const skeleton = screen.getByRole('status', { name: 'Loading Today' });
    // `.skel` holds it at opacity 0 and a 250 ms delayed animation shows it (today.css), so a fast load never flashes it.
    expect(skeleton).toHaveClass('skel');
    expect(screen.queryByRole('navigation', { name: 'Today at a glance' })).toBeNull();
  });

  it('error: says what failed and how to fix it, shows no old counts, and reloads', async () => {
    const client = new FixtureClient();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithApp(<TodaySourceContext.Provider value={source()}><TodayPage /></TodaySourceContext.Provider>, { client, queryClient, route: '/' });
    await screen.findByRole('navigation', { name: 'Today at a glance' });
    vi.spyOn(client, 'outbox').mockRejectedValueOnce(new Error('The store is in use.'));
    await act(() => queryClient.invalidateQueries());
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Today could not load.');
    expect(alert).toHaveTextContent('so no counts are shown rather than old ones: The store is in use. Reload Today to try again.');
    expect(screen.queryByRole('navigation', { name: 'Today at a glance' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Reload Today' }));
    expect(await screen.findByRole('navigation', { name: 'Today at a glance' })).toBeVisible();
  });
});
