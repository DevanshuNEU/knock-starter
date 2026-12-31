import type { IsoTime } from '@/api';
import { ageDays, formatDay, formatDayTime, formatSince } from '@/lib/format';
import type { ApplyRow, ApplyTodayView } from './source';
import { plural, shortDay } from './data';

/** Apply today's own read, kept by data source like every view. */
export const applyKey = (source: string) => ['today-apply', source] as const;

/** Rows shown before "Show N more": the day's aim. */
export const SHOWN = 5;

/**
 * When the job went up, in words, saying what the time is (the Jobs page's three kinds): "Posted 6 hours ago" from the
 * board's own time, "Posted today" or "Posted yesterday" from a board that gives only the day, "Found 3 hours ago" from
 * Knock's first sighting.
 */
export function postedWords(row: Pick<ApplyRow, 'listAt' | 'timeKind'>, asOf: IsoTime): string {
  if (row.timeKind === 'date') {
    const days = ageDays(row.listAt, asOf);
    return days <= 0 ? 'Posted today' : days === 1 ? 'Posted yesterday' : `Posted ${shortDay(row.listAt)}`;
  }
  const since = formatSince(row.listAt, asOf);
  return `${row.timeKind === 'posted' ? 'Posted' : 'Found'} ${since}`;
}

/** The exact time behind the words, for the hover: "Mon Dec 21, 09:42", or only the day when the board gave only that. */
export const postedExact = (row: Pick<ApplyRow, 'listAt' | 'timeKind'>): string =>
  row.timeKind === 'date' ? formatDay(row.listAt) : formatDayTime(row.listAt);

/** "2 of 5 today": the applications he made today against his aim; past it, "7 applied today". */
export const todayCount = ({ appliedToday: n, target }: Pick<ApplyTodayView, 'appliedToday' | 'target'>): string =>
  n > target ? `${n} applied today` : `${n} of ${target} today`;

/**
 * The prompt the build button copies: a chat with the resume attached turns it into the tailored one. Knock cannot
 * run Claude, so it names what the chat needs to start (the company, the exact title and the job link it reads the
 * description from) and leaves the build to the chat.
 */
export function resumePrompt(row: Pick<ApplyRow, 'title' | 'companyName' | 'url' | 'listAt'>): string {
  return [
    'Tailor my resume to this job. My resume is attached. Use only facts that are in it, and never invent a number, a skill or a date.',
    'The job description is at the job link: open it first.',
    '',
    `Company: ${row.companyName}`,
    `Role: ${row.title}`,
    `Job link: ${row.url}`,
    `Posted: ${shortDay(row.listAt)}`,
  ].join('\n');
}

/** What the list shows: the first five, or every row once he opened the rest. */
export function visibleRows(rows: readonly ApplyRow[], open: boolean): { rows: readonly ApplyRow[]; more: number } {
  const more = Math.max(rows.length - SHOWN, 0);
  return open ? { rows, more } : { rows: rows.slice(0, SHOWN), more };
}

/** The footer line under the rows: how many there are and how they are ordered. */
export function orderLine(total: number): string {
  return `${plural(total, 'fitting job')} from the last 48 hours. Big companies first, then E-Verify or H-1B history.`;
}

/** The empty card's words: nothing new at all, or everything new already answered. */
export function emptyWords(appliedToday: number): { title: string; body: string } {
  return appliedToday > 0
    ? { title: 'Nothing left to apply to today.', body: 'You applied to or passed every fitting job from the last 48 hours. New ones show here once Knock finds them.' }
    : { title: 'Nothing new in the last 48 hours.', body: 'New fitting jobs show here once Knock finds them.' };
}

/** The public E-Verify Employer Search (job plan step 7). It cannot be opened on a name, so Check E-Verify copies it. */
export const EVERIFY_SEARCH = 'https://www.e-verify.gov/e-verify-employer-search';

/** The line after Check E-Verify: where the name is, and what to do with what the search shows. */
export const everifyAsk = (name: string, copied: boolean): string =>
  copied
    ? `“${name}” is copied. Paste it in the search, then record what it shows.`
    : `Search for “${name}”, then record what it shows.`;

/** What he hears once his answer is saved. */
export const everifySaved = (name: string, value: 'enrolled' | 'not_enrolled'): string =>
  `Saved. ${name} is ${value === 'enrolled' ? 'enrolled' : 'not enrolled'} in E-Verify.`;
