import { Link } from 'react-router';
import { Check, ChevronRight, CircleAlert, CirclePause, TriangleAlert, type LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { formatDayTime } from '@/lib/format';
import { useNow } from '@/lib/use-now';
import { jobKindLabel } from '@/lib/status';
import { LastRuns } from '@/shell/last-runs';
import { Card } from './parts';
import { brokenState, KIND_SHORT, offLine, pausedOf, pausedRows, plural, sourceName, sourceRows, type SourceRow, type TodayData } from './data';
import type { JobSources } from './source';

/**
 * Question 4: is anything broken. Each job source out more than a day, by what failed (sites refusing Knock, a reader
 * switched off in an outage, sites not answering, board addresses gone, lists Knock cannot read), with how many boards,
 * how long, the fitting jobs a month it hid and what happens next; what waits for a moment (a pause Knock planned, or a system its owner took
 * down), apart, never red, and counting down to it; the readers off on purpose in one quiet line; and every job's last run.
 */
export function BrokenCard({ sites, jobs }: Pick<TodayData, 'sites' | 'jobs'>) {
  const now = useNow();
  const { failedBoards, failedJobs, partial, broken } = brokenState({ sites, jobs });
  const stopped = partial > 0 ? `${plural(partial, 'job')} stopped early and ${partial === 1 ? 'picks' : 'pick'} up next run.` : '';
  const rows = sites === null ? [] : sourceRows(sites, now);
  const paused = sites === null ? [] : pausedRows(sites, now);
  const off = offLine(sites);
  return (
    <Card area={broken ? 'bad' : 'calm'} id="broken" icon={broken ? TriangleAlert : Check} title={broken ? 'Broken' : sites === null ? 'Job sites not checked' : 'Nothing is broken'}>
      {broken ? (
        <ul className="rows">
          {rows.map((r) => <Source key={r.kind} row={r} />)}
          {failedJobs.map((j) => (
            <Fail key={j.job} icon={CircleAlert} name={jobKindLabel[j.job]} what={j.late ? `has not run since ${formatDayTime(j.startedAt)}` : `failed ${formatDayTime(j.startedAt)}`} />
          ))}
        </ul>
      ) : null}
      {paused.length > 0 ? (
        <ul className="rows paused" aria-label="On hold until a date">
          {paused.map((r) => (
            <li key={r.title} className="src">
              <CirclePause size={16} aria-hidden />
              <span className="site">{r.title}</span>
              <span className="cost none">{r.hidden > 0 ? `${r.hidden.toLocaleString('en-US')} fitting jobs a month` : 'No fitting jobs before'}</span>
              <span className="detail">{r.detail}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="notes">
        {sites === null ? (
          <p className="why" role="alert">Knock could not read the job sources&rsquo; status. Reload Today to try again.</p>
        ) : null}
        {rows.length > 0 || paused.length > 0 ? (
          <p className="why">{`Jobs a month: the fitting jobs these boards listed in the ${sites!.windowDays} days before they went out. Late jobs still come through once a read works.`}</p>
        ) : null}
        {jobs.length === 0 ? (
          <p className="why">Nothing has run yet.</p>
        ) : broken ? (
          failedJobs.length === jobs.length ? null : (
            <p className="okline hang"><Check size={16} aria-hidden /><span>{`Every other job ran. ${stopped}`.trim()}</span></p>
          )
        ) : (
          <>
            {sites !== null ? <p className="okline hang"><Check size={16} aria-hidden /><span>{paused.length > 0 ? 'Every other job source read in the last day.' : 'Every job source read in the last day.'}</span></p> : null}
            <p className="why">{stopped || 'Every job finished its last run.'}</p>
          </>
        )}
        {off ? <p className="why">{off}</p> : null}
      </div>
      <div className="brk-act bottom">
        {failedBoards + pausedOf(sites).boards > 0 ? <FailedBoards sites={sites!} out={failedBoards} paused={pausedOf(sites).boards} /> : null}
        {jobs.length > 0 ? (
          <details className="jobs">
            <summary><ChevronRight size={14} aria-hidden />{`Show all ${plural(jobs.length, 'job')}`}</summary>
            <div><LastRuns jobs={jobs} /></div>
          </details>
        ) : null}
      </div>
    </Card>
  );
}

/** One kind of failure: its name and what it hid on the first line, then where and how long, then what happens next. */
function Source({ row }: { row: SourceRow }) {
  return (
    <li className="src">
      <CircleAlert size={16} aria-hidden />
      <span className="site">{row.title}</span>
      <span className={row.hidden > 0 ? 'cost' : 'cost none'}>
        {row.hidden > 0 ? `${row.hidden.toLocaleString('en-US')} fitting jobs a month` : 'No fitting jobs before'}
      </span>
      <span className="detail">{`${row.detail} ${row.next}`}</span>
    </li>
  );
}

function Fail({ icon: Icon, name, what }: { icon: LucideIcon; name: string; what: string }) {
  return (
    <li className="fail">
      <Icon size={16} aria-hidden />
      <span className="site">{name}</span>
      <span className="what">{what}</span>
    </li>
  );
}

/** The boards that are out, then the ones on hold, by source, each opening its company page where the board can be fixed. */
function FailedBoards({ sites, out, paused }: { sites: JobSources; out: number; paused: number }) {
  const sources = [...sites.failing.filter((s) => s.kind !== 'paused'), ...sites.failing.filter((s) => s.kind === 'paused')];
  const count = [out > 0 ? `${plural(out, 'board')} out` : '', paused > 0 ? (out > 0 ? `${paused} on hold` : `${plural(paused, 'board')} on hold`) : ''].filter(Boolean).join(', ');
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button size="sm" className="tbtn">{`See ${count}`}</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[80vh] overflow-auto">
        <DialogTitle>{paused > 0 ? count : `${count} more than a day`}</DialogTitle>
        <DialogDescription>Each source with the boards it holds up, the costliest first{paused > 0 ? '; the ones on hold come last' : ''}. Open a company to fix its board.</DialogDescription>
        {sources.map((s) => (
          <section key={`${s.kind}-${s.ats}-${s.site}`} aria-label={`${sourceName(s)}, ${KIND_SHORT[s.kind]}`} className="grid gap-1">
            <h3 className="text-sm font-semibold">{`${sourceName(s)}, ${KIND_SHORT[s.kind]}, ${plural(s.boards, 'board')}`}</h3>
            <ul className="grid text-sm">
              {s.companies.map((b) => (
                <li key={`${s.site}-${b.companyId}`}>
                  <Link className="flex min-h-8 items-center underline decoration-input underline-offset-[3px] hover:decoration-current max-sm:min-h-11" to={`/companies/${b.companyId}`}>{b.company}</Link>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </DialogContent>
    </Dialog>
  );
}
