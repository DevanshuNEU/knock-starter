import type { CallsByChannel, DoneView, Id, IsoDate, IsoTime, JobRunSummary, NeedsYouView, OutboxItem, OutboxView, OutreachClient } from '@/api';
import { ageDays, formatDay, formatDayTime, formatLocalTime, formatMonth, formatWait } from '@/lib/format';
import { approvableDrafts, heldBack } from '../outbox/approve-batch';
import { heldApprovals } from '../outbox/outbox-patches';
import type { CallChangeRow, CallRow, CallsView, HoldZone, JobSources, OutSource, PrepFile, SavedInterview, TodaySource } from './source';

/** "Dec 8": the New York day of an instant, without the weekday the rest of the app shows. */
export const shortDay = (at: IsoTime): string => formatDay(at).replace(/^\w+ /, '');
/** "Dec 22" for a calendar date: noon UTC keeps it on its own day in New York. */
export const shortDate = (on: IsoDate): string => shortDay(`${on}T17:00:00Z`);

export const plural = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

const NY_MONTH = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: 'numeric' });
const monthOf = (at: IsoTime) => NY_MONTH.format(new Date(at));
const NY_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' });
/** "2026-12-18": the New York calendar date of an instant. */
export const nyDay = (at: IsoTime): IsoDate => NY_DAY.format(new Date(at));

export interface ReplyRow {
  touchId: Id;
  company: string;
  role: string | null;
  at: IsoTime;
  quote: string;
  /** Approved emails this reply holds at its company. */
  holds: number;
}

export interface InterviewRow {
  companyId: Id;
  name: string;
  /** The vault prep folder: the saved answer's, else the company name as a folder slug. */
  folder: string;
  /** When he closed it as interviewing; null for a company only his interview record or a kept call holds. */
  since: IsoTime | null;
  round: string | null;
  nextOn: IsoDate | null;
  /** The next call's time when a kept call states it. */
  nextAt: IsoTime | null;
}

export interface TodayData {
  asOf: IsoTime;
  replies: ReplyRow[];
  imports: { touchId: Id; revision: number; repliedAt: IsoTime }[];
  /** This month's interviews; null when the saved details could not be read. */
  interviews: InterviewRow[] | null;
  olderInterviews: number;
  /** First calls by channel, this week and all time (the Done view's own count). */
  calls: CallsByChannel;
  /** Calls Knock read from his mail, waiting for Keep or Not a call; null when they could not be read. */
  newCalls: CallRow[] | null;
  /** Calls his mail cancelled or moved, waiting for Keep or Not right; null when they could not be read. */
  callChanges?: CallChangeRow[] | null;
  drafts: { ready: number; pass: number; warn: number; blocked: number; total: number; first: Id | null };
  /** Approved emails a reply holds: back on his list, or parked; null when the hold zone could not be read. */
  holds: { back: { emails: number; companies: number }; parked: { emails: number; companies: number } } | null;
  needsHoldEmail: number;
  /** Job sources out more than a day, and the readers off on purpose; null when their status could not be read. */
  sites: JobSources | null;
  jobs: JobRunSummary[];
}

const ROLE: Record<string, string> = { engineer: 'Engineer', manager: 'Manager', founder: 'Founder', recruiter: 'Recruiter', alum: 'Alum' };

/** The reply's first line after the greeting: "Hi there," on its own line or opening the first one. */
export function firstLine(text: string): string {
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
  if (lines.length > 1 && /^(hi|hello|hey|dear|good \w+)\b[^.!?]{0,40},$/i.test(lines[0]!)) lines.shift();
  const line = (lines[0] ?? '').replace(/^(hi|hello|hey|dear)\b[^,.!?\n]{0,40},\s*/i, '');
  return line ? `${line[0]!.toUpperCase()}${line.slice(1)}` : line;
}

/** The quoted first line of a reply: a first sentence of 45 to 95 characters stands alone; else it is cut on a word near 100. */
export function quoteOf(line: string): string {
  const cut = line.endsWith('...');
  const text = line.replace(/\.\.\.$/, '').trim();
  const sentence = /^.{45,95}?[.!?](?=\s)/.exec(text)?.[0];
  if (sentence) return `${sentence.slice(0, -1)}\u2026`;
  if (text.length <= 100 && !cut) return text;
  return `${text.slice(0, 100).replace(/[\s,;:]+\S*$/, '')}\u2026`;
}

export const slugOf = (name: string): string => name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

/** The waiting replies, oldest first. `latest` is each thread's newest reply where the Outbox could read it. */
export function repliesOf(items: OutboxItem[], latest: Map<Id, { at: IsoTime; text: string }> = new Map()): ReplyRow[] {
  const held = heldApprovals(items);
  return items
    .filter((i) => i.group === 'replied')
    .map((i) => {
      const reply = latest.get(i.touchId);
      return {
        touchId: i.touchId,
        company: i.company.name,
        role: ROLE[i.person.roleKind] ?? null,
        at: reply?.at ?? i.at,
        quote: quoteOf(firstLine(reply?.text ?? i.preview)),
        holds: held.filter((h) => h.company.heldByTouchId === i.touchId).length,
      };
    })
    .sort((a, b) => a.at.localeCompare(b.at) || a.touchId - b.touchId);
}

/**
 * The interview rows: companies closed as interviewing this month, and any interview company with a call from today
 * on (a kept call from his mail, or his record's first call date). Each row's next date is the soonest of its saved
 * date and those. `older` counts the other interview rows Done holds.
 */
export function interviewsOf(done: DoneView, details: SavedInterview[], asOf: IsoTime, ahead: CallRow[] = []): { rows: InterviewRow[]; older: number } {
  const today = nyDay(asOf);
  const all = done.companies.filter((c) => c.outcome === 'interview');
  const rows = all
    .map((c): InterviewRow | null => {
      const saved = details.find((d) => d.companyId === c.company.id);
      const kept = ahead.filter((k) => k.companyId === c.company.id && k.callOn !== null && k.callOn >= today)
        .sort((a, b) => a.callAt!.localeCompare(b.callAt!))[0];
      const recorded = c.interview?.firstCallOn && c.interview.firstCallOn >= today ? c.interview.firstCallOn : null;
      const dates = [saved?.nextOn ?? null, kept?.callOn ?? null, recorded].filter((d): d is IsoDate => d !== null);
      const upcoming = dates.filter((d) => d >= today).sort()[0];
      const nextOn = upcoming ?? saved?.nextOn ?? null;
      const thisMonth = c.closedAt !== null && monthOf(c.closedAt) === monthOf(asOf);
      if (!thisMonth && upcoming === undefined) return null;
      return {
        companyId: c.company.id,
        name: c.company.name,
        folder: saved?.folder ?? slugOf(c.company.name),
        since: c.closedAt,
        round: saved?.round ?? null,
        nextOn,
        nextAt: kept && kept.callOn === nextOn ? kept.callAt : null,
      };
    })
    .filter((r): r is InterviewRow => r !== null)
    // A call ahead first, soonest first: that is the prep that matters next. Then the rest closed this month, newest
    // day first, one day's companies by name.
    .sort((a, b) => {
      const aNext = a.nextOn !== null && a.nextOn >= today ? a.nextOn : null;
      const bNext = b.nextOn !== null && b.nextOn >= today ? b.nextOn : null;
      if ((aNext === null) !== (bNext === null)) return aNext === null ? 1 : -1;
      if (aNext !== null && bNext !== null) return aNext.localeCompare(bNext) || a.name.localeCompare(b.name);
      if ((a.since === null) !== (b.since === null)) return a.since === null ? 1 : -1;
      if (a.since === null || b.since === null) return (a.nextOn ?? '').localeCompare(b.nextOn ?? '') || a.name.localeCompare(b.name);
      return nyDay(b.since).localeCompare(nyDay(a.since)) || a.name.localeCompare(b.name);
    });
  return { rows, older: all.length - rows.length };
}

export function draftsOf(items: OutboxItem[], unsaved: (messageId: Id) => boolean): TodayData['drafts'] {
  const ready = approvableDrafts(items, unsaved);
  const back = heldBack(items, unsaved);
  const warn = ready.filter((d) => d.warnCount > 0).length;
  return {
    ready: ready.length,
    pass: ready.length - warn,
    warn,
    blocked: back.blocked,
    total: ready.length + back.blocked + back.unsaved,
    first: ready[0]?.touchId ?? null,
  };
}

const holdCounts = (zone: HoldZone): NonNullable<TodayData['holds']> => ({
  back: { emails: zone.back.emails, companies: zone.back.companies.length },
  parked: { emails: zone.parked.emails, companies: zone.parked.companies.length },
});

const needsHoldEmail = (view: NeedsYouView) => view.open.filter((i) => i.needsHim && i.holdsEmail).length;

/**
 * Everything Today shows, in one read. The Outbox, Done, Needs you, the imported replies and the last runs must all
 * answer, or the page shows its error and no counts. The saved interview details and the job sites are partial:
 * when one fails, only its card says so.
 */
export async function loadToday(client: OutreachClient, source: TodaySource, unsaved: (messageId: Id) => boolean = () => false): Promise<TodayData> {
  const settle = <T,>(p: Promise<T>) => p.then((v) => v, () => null);
  const [outbox, done, needs, imports, shell, details, sites, calls, holds] = await Promise.all([
    client.outbox(), client.done(), client.needsYou(), client.importedReplies(), client.shell(),
    settle(source.interviewDetails()), settle(source.jobSources()), settle(source.calls?.() ?? Promise.resolve({ new: [], ahead: [], changes: [] })),
    settle(source.holds?.() ?? Promise.resolve({ parked: { emails: 0, companies: [] }, back: { emails: 0, companies: [] } })),
  ]);
  // Each waiting reply's newest message (a thread's list row carries its first reply's time). A thread that cannot be
  // read keeps its list row's time and preview.
  const latest = new Map<Id, { at: IsoTime; text: string }>();
  await Promise.all(outbox.items.filter((i) => i.group === 'replied').map(async (i) => {
    const reply = await settle(client.outboxDetail(i.touchId).then((d) => d.reply));
    if (reply) latest.set(i.touchId, { at: reply.at, text: reply.text });
  }));
  return build({ outbox, done, needs, imports, jobs: shell.jobs, details, sites, calls, holds, latest }, unsaved);
}

export function build(
  r: {
    outbox: OutboxView; done: DoneView; needs: NeedsYouView; imports: { touchId: Id; revision: number; repliedAt: IsoTime }[]; jobs: JobRunSummary[];
    details: SavedInterview[] | null; sites: JobSources | null; calls?: CallsView | null; holds?: HoldZone | null; latest?: Map<Id, { at: IsoTime; text: string }>;
  },
  unsaved: (messageId: Id) => boolean = () => false,
): TodayData {
  const asOf = r.outbox.asOf;
  const interviews = r.details === null ? null : interviewsOf(r.done, r.details, asOf, r.calls?.ahead ?? []);
  return {
    asOf,
    replies: repliesOf(r.outbox.items, r.latest),
    imports: r.imports.map(({ touchId, revision, repliedAt }) => ({ touchId, revision, repliedAt })),
    interviews: interviews?.rows ?? null,
    olderInterviews: interviews?.older ?? r.done.companies.filter((c) => c.outcome === 'interview').length,
    calls: r.done.metrics.calls,
    newCalls: r.calls === undefined ? [] : r.calls === null ? null : r.calls.new,
    callChanges: r.calls === undefined ? [] : r.calls === null ? null : r.calls.changes,
    drafts: draftsOf(r.outbox.items, unsaved),
    holds: r.holds === undefined ? { back: { emails: 0, companies: 0 }, parked: { emails: 0, companies: 0 } } : r.holds === null ? null : holdCounts(r.holds),
    needsHoldEmail: needsHoldEmail(r.needs),
    sites: r.sites,
    jobs: r.jobs,
  };
}

/** "from May to September" or "in May": the months the old imported replies came in. */
export function importMonths(imports: TodayData['imports']): string {
  const sorted = imports.map((i) => i.repliedAt).sort();
  const first = formatMonth(sorted[0]!);
  const last = formatMonth(sorted.at(-1)!);
  return first === last ? `in ${first}` : `from ${first} to ${last}`;
}

/** The prep files Today names, in the order he reads them, and the practice runs. */
const KNOWN: Record<string, string> = { 'brief.md': 'Brief', 'answers.md': 'Practice answers', 'research.md': 'Company research' };
const ROUNDS = new Set(['first', 'second', 'third', 'final', 'engineer', 'recruiter', 'manager', 'founder', 'onsite', 'technical']);
const ORDER = ['Brief', 'round', 'Practice answers', 'Company research'];

export function prepOf(files: PrepFile[]): { rows: { name: string; label: string; at: IsoTime }[]; runs: number; lastRun: IsoTime | null } {
  const top = files.filter((f) => !f.name.includes('/'));
  const rows = top.flatMap((f) => {
    if (KNOWN[f.name]) return [{ name: f.name, label: KNOWN[f.name]!, at: f.modifiedAt }];
    const round = /^(.+)-round\.md$/.exec(f.name)?.[1];
    if (!round) return [];
    const word = ROUNDS.has(round) ? `${round[0]!.toUpperCase()}${round.slice(1)} round notes` : 'Round notes';
    return [{ name: f.name, label: word, at: f.modifiedAt }];
  });
  const rank = (label: string) => ORDER.indexOf(label.toLowerCase().endsWith('round notes') ? 'round' : label);
  rows.sort((a, b) => rank(a.label) - rank(b.label) || b.at.localeCompare(a.at) || a.name.localeCompare(b.name));
  const runs = files.filter((f) => f.name.startsWith('dry-runs/')).map((f) => f.modifiedAt).sort();
  return { rows, runs: runs.length, lastRun: runs.at(-1) ?? null };
}

const SITE_NAME: Record<string, string> = {
  icims: 'iCIMS', workday: 'Workday', teamtailor: 'Teamtailor', greenhouse: 'Greenhouse', ashby: 'Ashby', lever: 'Lever',
  workable: 'Workable', smartrecruiters: 'SmartRecruiters', bamboohr: 'BambooHR', oracle_orc: 'Oracle', successfactors: 'SuccessFactors',
  join_com: 'JOIN', jazzhr: 'JazzHR', breezy: 'Breezy', recruitee: 'Recruitee', eightfold: 'Eightfold', personio: 'Personio',
  careers_site: 'Company careers sites', jobvite: 'Jobvite', pinpoint: 'Pinpoint', rippling: 'Rippling', apple: 'Apple',
  google: 'Google', amazon: 'Amazon', workday_sitemap: 'Workday sitemaps',
};
export const siteName = (host: string): string => SITE_NAME[host] ?? `${host[0]!.toUpperCase()}${host.slice(1)}`;

/** A job that needs a look: its last run failed, or it has not run when it should have. */
export const jobFailed = (j: JobRunSummary): boolean => j.status === 'failed' || j.late;

/** What is broken: the failing sources less the ones Knock paused on purpose (`pausedOf`), and the failed jobs. */
export function brokenState({ sites, jobs }: Pick<TodayData, 'sites' | 'jobs'>) {
  const failing = (sites?.failing ?? []).filter((s) => s.kind !== 'paused');
  const failedBoards = failing.reduce((n, s) => n + s.boards, 0);
  const hidden = failing.reduce((n, s) => n + s.fittingPerMonth, 0);
  const failedJobs = jobs.filter(jobFailed);
  const partial = jobs.filter((j) => j.status === 'partial' && !j.late).length;
  return { failing: failing.length, failedBoards, hidden, failedJobs, partial, broken: failing.length > 0 || failedJobs.length > 0 };
}

/** The boards a planned pause holds, and the fitting jobs a month they listed: hidden, but not a failure. */
export function pausedOf(sites: JobSources | null): { boards: number; hidden: number } {
  const paused = (sites?.failing ?? []).filter((s) => s.kind === 'paused');
  return { boards: paused.reduce((n, s) => n + s.boards, 0), hidden: paused.reduce((n, s) => n + s.fittingPerMonth, 0) };
}

type Kind = OutSource['kind'];
const KIND_ORDER: Kind[] = ['refused', 'off', 'stopped', 'dead', 'unreadable'];
const KIND_TITLE: Record<Kind, string> = {
  refused: 'Sites refusing Knock', stopped: 'Sites not answering', off: 'switched off', dead: 'Board addresses gone',
  unreadable: 'Lists Knock cannot read', paused: 'paused',
};
/** What a source is doing, after its name, in the failed boards list. */
export const KIND_SHORT: Record<Kind, string> = {
  refused: 'refusing Knock', stopped: 'not answering', off: 'switched off', dead: 'board addresses gone', unreadable: 'Knock cannot read it', paused: 'on hold',
};
const NEXT: Record<OutSource['next'], string> = {
  daily: 'Knock tries again once a day.',
  retry_days: 'Knock tries again in 1 to 3 days.',
  off_until_answers: 'Off until its servers answer.',
  off: 'Off until it is turned back on.',
  new_address: 'Needs a new board address.',
  reader_fix: 'Needs a change to Knock\u2019s reader.',
  test: 'On hold until its test passes.',
  read_again: 'Knock reads them again after the pause.',
  vendor_back: 'Off until it is turned back on.',
};

/** "Workday wd5", "careers.cisco.com", "Ashby": one source as he reads it. */
export function sourceName(s: Pick<OutSource, 'ats' | 'site'>): string {
  if (s.ats === 'careers_site') return s.site;
  if (s.site !== s.ats && s.site.endsWith('.myworkdayjobs.com')) return `Workday ${s.site.split('.')[0]}`;
  return siteName(s.ats);
}

const DAY_MS = 86_400_000;
const daysOut = (since: IsoTime, asOf: IsoTime) => Math.max(1, Math.floor((Date.parse(asOf) - Date.parse(since)) / DAY_MS));
const failingDays = (since: IsoTime, asOf: IsoTime) => Math.floor((Date.parse(asOf) - Date.parse(since)) / DAY_MS);

const list = (names: string[], max = 3): string => {
  const shown = names.length > max ? [...names.slice(0, max), `${names.length - max} more`] : names;
  return shown.length > 1 ? `${shown.slice(0, -1).join(', ')} and ${shown.at(-1)}` : (shown[0] ?? '');
};

/** "in 19 hours 38 min, Sun Dec 27, 19:01", or null once the moment has come. */
const inWait = (at: IsoTime, now: IsoTime): string | null => {
  const wait = formatWait(at, now);
  return wait === null ? null : `in ${wait}, ${formatDayTime(at)}`;
};
const soonest = (times: (IsoTime | null)[]): IsoTime | null => times.filter((t): t is IsoTime => t !== null).sort()[0] ?? null;

/** What Knock does next about a failing source: a countdown to the crawler's own next try when it has one. */
function nextOf(s: OutSource): string {
  if (s.kind === 'off' && s.until !== null) return `${siteName(s.ats)}\u2019s own estimate was ${formatDay(s.until)}. Off until it is turned back on.`;
  return NEXT[s.next];
}
function nextTry(mine: OutSource[], now: IsoTime): string | null {
  const at = soonest(mine.filter((s) => s.next === 'daily' || s.next === 'retry_days').map((s) => s.nextTryAt));
  if (at === null) return null;
  const wait = inWait(at, now);
  return wait === null ? 'The next try is due now.' : `Next try ${wait}.`;
}

export interface SourceRow {
  kind: Kind;
  title: string;
  /** Boards, where and how long: "499 boards on Workday (7 data centers) and Eightfold, out up to 57 days.", or, when
   * the boards began failing later than their last good read, "1 board on Lever, last read well 4 days ago, failing
   * 2 days." */
  detail: string;
  next: string;
  boards: number;
  /** Fitting jobs a month these boards listed before they went out. */
  hidden: number;
}

/**
 * The Broken card's source rows: one per kind of failure, the costliest first. Each names its careers systems (a
 * Workday refusal counts its data centers, a careers site is its host), how many boards and how long, and what Knock
 * does next, with a countdown when that is another try.
 */
export function sourceRows(sites: JobSources, now: IsoTime): SourceRow[] {
  const rows: SourceRow[] = [];
  for (const kind of KIND_ORDER) {
    const mine = sites.failing.filter((s) => s.kind === kind);
    if (mine.length === 0) continue;
    const boards = mine.reduce((n, s) => n + s.boards, 0);
    const hidden = mine.reduce((n, s) => n + s.fittingPerMonth, 0);
    const oldest = mine.map((s) => s.outSince).sort()[0]!;
    const days = daysOut(oldest, sites.asOf);
    const upTo = mine.length > 1 ? 'up to ' : '';
    // Last read well days ago is not the same as failing for days: a board read once a week whose read failed today
    // has been out a week but failing a day.
    const failing = failingDays(mine.map((s) => s.failingSince).sort()[0]!, sites.asOf);
    const out = failing >= days ? `out ${upTo}${plural(days, 'day')}`
      : `last read well ${upTo}${plural(days, 'day')} ago, failing ${failing < 1 ? 'under a day' : `${upTo}${plural(failing, 'day')}`}`;
    // Careers systems by boards, most first; a careers site by its host; Workday refusals by data center.
    const by = new Map<string, { boards: number; centers: number }>();
    for (const s of mine) {
      const key = s.ats === 'careers_site' ? s.site : siteName(s.ats);
      const at = by.get(key) ?? { boards: 0, centers: 0 };
      by.set(key, { boards: at.boards + s.boards, centers: at.centers + (s.site.endsWith('.myworkdayjobs.com') ? 1 : 0) });
    }
    const names = [...by.entries()].sort((a, b) => b[1].boards - a[1].boards || a[0].localeCompare(b[0]))
      .map(([name, v]) => (v.centers > 1 ? `${name} (${v.centers} data centers)` : name));
    const title = kind === 'off' ? `${list(names)} ${KIND_TITLE.off}` : KIND_TITLE[kind];
    const detail = kind === 'off' ? `${plural(boards, 'board')}, ${out}.` : `${plural(boards, 'board')} on ${list(names)}, ${out}.`;
    const next = nextTry(mine, now) ?? [...new Set(mine.map(nextOf))].join(' ');
    rows.push({ kind, title, detail, next, boards, hidden });
  }
  return rows.sort((a, b) => b.hidden - a.hidden || b.boards - a.boards);
}

type Gate = JobSources['gates'][number];
export type HoldRow = Pick<SourceRow, 'title' | 'detail' | 'hidden'>;

/** Where one Workday server's test stands: refused or unanswered today, a step due or under way, or good so far. */
function testState(g: Gate, now: IsoTime): 'failed' | 'running' | 'good' {
  if (g.state === 'shut' || g.lastGood === false) return 'failed';
  const midRound = g.nextAt === g.jobsAt; // robots.txt answered well, the list page is next
  return midRound || g.nextAt === null || formatWait(g.nextAt, now) === null ? 'running' : 'good';
}

/** Before the test: the countdown to it, when the first new roles could show, and when the rest starts to come back. */
function beforeTest(gates: Gate[], held: string, now: IsoTime): Omit<HoldRow, 'hidden'> {
  const at = soonest(gates.map((g) => g.nextAt));
  const jobs = soonest(gates.map((g) => g.jobsAt));
  const opens = soonest(gates.map((g) => g.opensAt));
  if (at === null || jobs === null || opens === null) return { title: 'Workday paused on purpose', detail: `${held}. No test is planned.` };
  const wait = formatWait(at, now);
  const first = formatDay(jobs) === formatDay(at) ? formatLocalTime(jobs) : formatDayTime(jobs);
  return {
    title: wait === null ? 'Workday test is due now' : `Workday test in ${wait}`,
    detail: `${wait === null ? 'It starts on Knock\u2019s next run' : formatDayTime(at)}. The first new roles could show around ${first}. After ${plural(gates[0]!.canaryDays, 'good day')}, the ${held} come back bit by bit from ${formatDayTime(opens)}.`,
  };
}

/**
 * Workday's row while its boards are on hold: a countdown to the test, then what the test really did, from the sweep's
 * own state and times (`outreach.crawl.sweep.gate_times`). A moment that has come reads "due now", never zero.
 */
function workdayRow(gates: Gate[], boards: number, now: IsoTime): Omit<HoldRow, 'hidden'> {
  const held = plural(boards, 'board');
  if (gates.every((g) => g.state === 'closed')) return beforeTest(gates, held, now);
  const open = gates.filter((g) => g.state === 'open');
  const gaveUp = gates.filter((g) => g.state === 'given_up');
  const left = gates.filter((g) => g.state !== 'open' && g.state !== 'given_up');
  const failed = left.filter((g) => testState(g, now) === 'failed');
  const going = left.filter((g) => testState(g, now) !== 'failed');
  const some = (these: Gate[]) => `${these.length} of ${gates.length} servers`;

  // What each server that has not passed does next, then when the boards can be back.
  const step = soonest(going.map((g) => g.nextAt));
  const retry = soonest(failed.map((g) => g.nextAt));
  const ends = soonest(failed.map((g) => g.givesUpAt));
  const who = failed.length === gates.length ? 'No server passed' : `${some(failed)} failed`;
  const after: string[] = [];
  if (step !== null) after.push(`Next check ${inWait(step, now) ?? 'due now'}.`);
  if (retry !== null) after.push(`${who}, next try ${inWait(retry, now) ?? 'due now'}.`);
  else if (ends !== null) after.push(`${who}. Knock stops asking on ${formatDay(ends)}, then job alerts carry them.`);
  if (gaveUp.length > 0) after.push(`Knock gave up on ${some(gaveUp)}, job alerts carry them.`);
  const opens = soonest(left.map((g) => g.opensAt));

  if (open.length > 0) {
    const title = left.length + gaveUp.length === 0 ? 'Workday test passed' : `Workday test passed on ${some(open)}`;
    return { title, detail: [`${held} still to come back, bit by bit, the ones with fitting jobs first.`, ...after].join(' ') };
  }
  if (opens !== null) after.push(`The ${held} can come back bit by bit from ${formatDayTime(opens)}.`);
  const detail = after.join(' ');
  if (going.length === 0) return { title: 'Workday test failed', detail };
  if (going.some((g) => testState(g, now) === 'running')) return { title: 'Workday test running now', detail };
  const best = Math.max(...going.map((g) => g.goodDays));
  return { title: `Workday test passed ${best} of ${plural(gates[0]!.canaryDays, 'day')}`, detail };
}

type Comeback = JobSources['comebacks'][number];

/**
 * A system its owner took down, while Knock's daily test decides (`outreach.crawl.comeback`): the countdown to the first
 * try, then a failed try with the next one, then the boards coming back after a pass.
 */
function comebackRow(c: Comeback, boards: number, now: IsoTime): Omit<HoldRow, 'hidden'> {
  const name = siteName(c.ats);
  const held = plural(boards, 'board');
  const every = c.names.length === 2 ? 'both answer' : c.names.length === 1 ? 'it answers' : 'all answer';
  if (c.state === 'passed') {
    const last = c.backBy !== null && formatWait(c.backBy, now) !== null ? `by ${formatDayTime(c.backBy)}` : 'on Knock\u2019s next runs';
    return { title: `${name} test passed`, detail: `${held} still to come back, bit by bit, the last ${last}.` };
  }
  const at = c.nextAt ?? now;
  const wait = formatWait(at, now);
  if (c.state === 'failed') {
    const next = wait === null ? 'The next try is due now' : `Next try in ${wait}, ${formatDayTime(at)}`;
    return { title: `${name} test failed`, detail: `${list(c.failed)} gave no job list. ${next}. The ${held} stay on hold until ${every}.` };
  }
  return {
    title: wait === null ? `${name} test is due now` : `${name} test in ${wait}`,
    detail: `${wait === null ? 'It starts on Knock\u2019s next run' : `${formatDayTime(at)}, ${name}\u2019s own estimate`}. Knock asks ${list(c.names)} for one page each. If ${every}, the ${held} come back bit by bit over a day. If not, it tries again the next day.`,
  };
}

/**
 * What waits for a moment, one row per careers system, the costliest first: "Workday test in 9 days 19 hours" with its
 * day and what follows (`workdayRow`), and "iCIMS test in 2 days 4 hours" for a system its owner took down
 * (`comebackRow`); one with no test of its own: "may be back in 3 days", in days, as it is its owner's estimate.
 */
export function pausedRows(sites: JobSources, now: IsoTime): HoldRow[] {
  const paused = sites.failing.filter((s) => s.kind === 'paused');
  return [...new Set(paused.map((s) => s.ats))].map((ats) => {
    const mine = paused.filter((s) => s.ats === ats).sort((a, b) => b.boards - a.boards);
    const { boards, hidden } = pausedOf({ ...sites, failing: mine });
    const name = siteName(ats);
    const until = soonest(mine.map((s) => s.until));
    const test = sites.comebacks.find((c) => c.ats === ats);
    if (test) return { ...comebackRow(test, boards, now), hidden };
    if (mine[0]!.next === 'vendor_back') {
      const days = until === null ? 0 : ageDays(now, until);
      const title = days < 1 ? `Waiting for ${name}` : `${name} may be back ${days === 1 ? 'tomorrow' : `in ${plural(days, 'day')}`}`;
      const day = until === null ? 'names no day yet' : `is ${formatDay(until)} at the earliest`;
      return { title, detail: `${plural(boards, 'board')}. ${name}\u2019s own estimate ${day}, so it may slip. ${NEXT.vendor_back}`, hidden };
    }
    if (mine.some((s) => s.next === 'test')) return { ...workdayRow(sites.gates, boards, now), hidden };
    const wait = until === null ? null : inWait(until, now);
    return { title: `${name} paused on purpose`, detail: `${plural(boards, 'board')}. Knock reads them again ${wait ?? 'on its next runs'}.`, hidden };
  }).sort((a, b) => b.hidden - a.hidden);
}

/**
 * "SmartRecruiters (63 boards), Pinpoint (5 boards) and 2 careers sites whose robots.txt says no": the readers off on
 * purpose and the sites that ask Knock to stay out, or null when there is none.
 */
export function offLine(sites: JobSources | null): string | null {
  const off = sites?.off ?? [];
  if (off.length === 0) return null;
  const readers = off.filter((o) => !o.site.includes('.'));
  const kept = off.length - readers.length;
  const names = readers.map((o) => `${siteName(o.site)} (${plural(o.boards, 'board')})`);
  if (kept > 0) names.push(`${plural(kept, 'careers site')} whose robots.txt says no`);
  return `Off on purpose: ${list(names, names.length)}.`;
}

const sentence = (parts: string[]) => {
  const text = parts.length > 1 ? `${parts.slice(0, -1).join(', ')}, and ${parts.at(-1)}` : (parts[0] ?? '');
  return text ? `${text[0]!.toUpperCase()}${text.slice(1)}.` : '';
};

const allRead = (sites: JobSources): string => (pausedOf(sites).boards > 0 ? 'no job source is failing' : 'every job source read in the last day');

/** Nothing waits: no reply, interview, new call, draft, hold back on his list, Needs you item, old import, failing site or failed job. Parked emails wait on nobody. */
export function isIdle(d: TodayData): boolean {
  return d.replies.length === 0 && (d.interviews?.length ?? 0) === 0 && (d.newCalls?.length ?? 0) === 0 && (d.callChanges?.length ?? 0) === 0 && d.drafts.total === 0 && (d.holds?.back.emails ?? 0) === 0 &&
    d.needsHoldEmail === 0 && d.imports.length === 0 && !brokenState(d).broken;
}

/** The next interview with a date, from today on. */
export function nextInterview(d: TodayData): InterviewRow | null {
  const today = nyDay(d.asOf);
  return (d.interviews ?? []).filter((c) => c.nextOn !== null && c.nextOn >= today)
    .sort((a, b) => a.nextOn!.localeCompare(b.nextOn!))[0] ?? null;
}

/**
 * The one sentence that answers the four questions: the replies in the strong part, then, muted, what is broken and
 * whether an interview has a date. A failure leads the muted part; when nothing failed the interview does.
 */
export function headline(d: TodayData): { strong: string; rest: string } {
  if (isIdle(d)) {
    return {
      strong: 'Nothing waits on you.',
      rest: d.sites === null ? 'No reply, no interview date and no draft to approve.' : `No reply, no interview date, no draft to approve, and ${allRead(d.sites)}.`,
    };
  }
  const n = d.replies.length;
  const strong = n === 0 ? 'No reply is waiting on you.' : `${plural(n, 'reply is', 'replies are')} waiting on you.`;
  const { failedJobs, failing } = brokenState(d);
  const next = nextInterview(d);
  const ivs = d.interviews ?? [];
  const interview = next ? `the next interview is ${next.name} on ${shortDate(next.nextOn!)}`
    : ivs.length > 0 && ivs.every((c) => c.nextOn === null) ? 'no interview has a date yet' : null;
  const broken = failing > 0 ? `${plural(failing, 'job source is', 'job sources are')} failing`
    : failedJobs.length > 0 ? `${plural(failedJobs.length, 'job')} failed ${failedJobs.length === 1 ? 'its' : 'their'} last run`
      : d.sites !== null ? allRead(d.sites) : null;
  const lead = failing > 0 || failedJobs.length > 0;
  const parts = (lead ? [broken, interview] : [interview, broken]).filter((p): p is string => p !== null);
  return { strong, rest: sentence(parts) };
}

/** The strip's four counts, each with its one-line detail. */
export function stripOf(d: TodayData) {
  const r = d.replies;
  const names = r.length > 2 ? `${r.slice(0, 2).map((x) => x.company).join(', ')} and ${r.length - 2} more` : r.map((x) => x.company).join(' and ');
  const days = [...new Set(r.map((x) => shortDay(x.at)))];
  const replySub = r.length === 0 ? 'None right now'
    : r.length === 1 ? `${names}, ${days[0]}`
      : days.length === 1 ? `${names}, ${r.length === 2 ? 'both' : 'all'} ${days[0]}` : `${names}, since ${shortDay(r[0]!.at)}`;
  const ivs = d.interviews;
  const next = nextInterview(d);
  const fresh = d.newCalls?.length ?? 0;
  const moved = d.callChanges?.length ?? 0;
  const confirm = [fresh > 0 ? plural(fresh, 'new call') : '', moved > 0 ? plural(moved, 'call change') : ''].filter(Boolean).join(' and ');
  const ivSub = ivs === null ? 'Could not read the dates' : confirm ? `${confirm} to confirm` : ivs.length === 0 ? 'None this month'
    : next ? `Next is ${next.name} on ${shortDate(next.nextOn!)}` : ivs.every((c) => c.nextOn === null) ? 'None has a date yet' : 'No date ahead';
  const { pass, warn, blocked, total, ready } = d.drafts;
  const draftSub = total === 0 ? 'Next drafts after the morning run' : `${pass} pass, ${warn} warn, ${blocked} blocked`;
  const { failing, failedBoards, hidden, failedJobs, broken } = brokenState(d);
  const waiting = pausedOf(d.sites).hidden;
  const siteSub = d.sites === null ? 'Could not read their status'
    : hidden > 0 ? `${hidden.toLocaleString('en-US')} fitting jobs a month hidden${waiting > 0 ? `, ${waiting.toLocaleString('en-US')} on hold` : ''}`
      : waiting > 0 && failedJobs.length === 0 ? `${waiting.toLocaleString('en-US')} fitting jobs a month on hold`
      : failedBoards > 0 ? `${plural(failedBoards, 'board')} out`
      : failedJobs.length > 0 ? `${plural(failedJobs.length, 'job')} failed, see Broken` : 'Every job ran cleanly';
  return {
    reply: { n: r.length, label: r.length === 1 ? 'reply waiting' : 'replies waiting', sub: replySub },
    iv: { n: ivs?.length ?? null, label: 'interviewing', sub: ivSub },
    draft: { n: ready, label: ready === 1 ? 'draft to approve' : 'drafts to approve', sub: draftSub },
    site: { n: d.sites === null ? null : failing, label: failing === 1 ? 'job source failing' : 'job sources failing', sub: siteSub, area: broken ? ('bad' as const) : ('calm' as const) },
  };
}
