import { useState } from 'react';
import { CircleCheck, ExternalLink } from 'lucide-react';
import { queryKeys, usePageClient, type JobAlertBoard, type JobAlertReader, type JobAlertsView } from '@/api';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { formatDay, formatDayTime } from '@/lib/format';
import { usePendingWrite, useViewQuery } from '@/pending/pending';
import { cn } from '@/lib/utils';

/**
 * Set up job alerts (Dec 22). Cloudflare refuses Knock's Workday reads, so the boards that listed the most fitting jobs
 * reach Jobs only through each employer's own email job alert. One grouped item: what to do and with which address, then
 * the boards by jobs a month, each with its careers site and a tick. A tick is kept and shown done, and can be taken
 * back. Not red and never in the badge (Needs you's rule of Dec 20: only what holds up an email or is his own call).
 * Under the list, what the alert emails brought so far, with the alerts Knock could not read as a count.
 */

const SHOWN = 8;
const CHIP = 'h-8 px-3 text-xs max-sm:h-11 max-sm:min-w-11';

export function JobAlerts() {
  const client = usePageClient('needs-you');
  const query = useViewQuery(queryKeys.jobAlerts, () => client.jobAlerts());
  const [all, setAll] = useState(false);
  const mark = useMark();
  const view = query.data;
  if (!view || view.boards.length === 0) return null;
  const todo = view.boards.filter((b) => b.setAt === null);
  const done = view.boards.filter((b) => b.setAt !== null);
  const rows = [...todo, ...done];
  const shown = all ? rows : rows.slice(0, SHOWN);
  const shared = sharedTenants(view.boards);
  const hidden = rows.length - shown.length;
  const total = view.boards.length;
  return (
    <section aria-labelledby="ny-alerts">
      <div className="mt-6 mb-2 flex items-baseline gap-2">
        <h2 id="ny-alerts" className="text-sm font-semibold">
          Set up job alerts
        </h2>
        <span className="text-sm text-muted-foreground tabular-nums" data-testid="ny-alerts-progress">
          {`${view.setCount} of ${total} set`}
        </span>
      </div>
      {todo.length > 0 ? (
        <div className="mb-3 grid max-w-2xl gap-1 text-sm">
          <p>{`Knock cannot read these ${total} Workday boards, so their jobs reach Jobs only by email. They listed about ${view.jobsPerMonth} jobs a month for you.`}</p>
          <p className="text-muted-foreground">
            {view.mailbox ? (
              <>
                Sign up on each careers site with <span className="font-medium text-foreground">{view.mailbox}</span>
                {'. Alert filters: United States, software or engineering, daily.'}
              </>
            ) : (
              'Knock has no mailbox it can read alerts in. Sign up anyway; the alerts wait in your inbox.'
            )}
          </p>
        </div>
      ) : (
        <p className="mb-3 max-w-2xl text-sm text-muted-foreground">{`Alerts are set on all ${total} boards. Their jobs come into Jobs as the emails arrive.`}</p>
      )}
      <Card className="gap-0 overflow-hidden py-0">
        <ul>
          {shown.map((b) => (
            <BoardRow key={b.boardId} b={b} site={shared.has(tenantOf(b.careersUrl)) ? siteOf(b.careersUrl) : null} onMark={(set) => mark(b, set)} />
          ))}
        </ul>
      </Card>
      {hidden > 0 ? (
        <Button type="button" size="sm" variant="ghost" className={cn(CHIP, 'mt-1')} onClick={() => setAll(true)}>
          {`Show ${hidden} more`}
        </Button>
      ) : null}
      <ReaderLine reader={view.reader} anySet={view.setCount > 0} />
    </section>
  );
}

/** One employer can run several careers sites (HPE has three); those rows name their site so he can tell them apart. */
function tenantOf(url: string): string {
  try {
    return new URL(url).hostname.split('.')[0] ?? url;
  } catch {
    return url;
  }
}

function siteOf(url: string): string {
  try {
    return new URL(url).pathname.split('/').filter(Boolean).pop() ?? '';
  } catch {
    return '';
  }
}

function sharedTenants(boards: JobAlertBoard[]): Set<string> {
  const seen = new Map<string, number>();
  for (const b of boards) seen.set(tenantOf(b.careersUrl), (seen.get(tenantOf(b.careersUrl)) ?? 0) + 1);
  return new Set([...seen].filter(([, n]) => n > 1).map(([t]) => t));
}

function BoardRow({ b, site, onMark }: { b: JobAlertBoard; site: string | null; onMark: (set: boolean) => void }) {
  const set = b.setAt !== null;
  return (
    <li className="flex flex-col gap-2 border-b px-4 py-2.5 text-sm last:border-b-0 sm:flex-row sm:items-center sm:gap-4" data-testid="job-alert-row">
      <div className="grid min-w-0 flex-1 gap-0.5">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className={cn('font-medium', set && 'text-muted-foreground')}>{b.company}</span>
          {site ? <span className="text-muted-foreground">{`${site} site`}</span> : null}
          <span className="text-muted-foreground tabular-nums">{`${b.jobsPerMonth} ${b.jobsPerMonth === 1 ? 'job' : 'jobs'} a month`}</span>
        </p>
        {set ? (
          <p className="inline-flex items-center gap-1.5 text-xs text-ok">
            <CircleCheck aria-hidden className="size-3.5" />
            {`Alert set ${formatDay(b.setAt!)}${b.jobsFound > 0 ? `. ${b.jobsFound} ${b.jobsFound === 1 ? 'job' : 'jobs'} in so far` : ''}`}
          </p>
        ) : null}
      </div>
      <div className="flex gap-2">
        {set ? (
          <Button type="button" size="sm" variant="ghost" className={CHIP} aria-label={`Mark ${b.company} not set`} onClick={() => onMark(false)}>
            Undo
          </Button>
        ) : (
          <>
            <Button asChild size="sm" variant="outline" className={CHIP}>
              <a href={b.careersUrl} target="_blank" rel="noreferrer" aria-label={`Open the ${b.company} careers site in a new tab`}>
                Open careers site
                <ExternalLink aria-hidden />
              </a>
            </Button>
            <Button type="button" size="sm" className={CHIP} aria-label={`Mark the ${b.company} alert set`} onClick={() => onMark(true)}>
              Mark set
            </Button>
          </>
        )}
      </div>
    </li>
  );
}

/** What the alert emails brought so far, in one quiet line; a mailbox Knock could not read says so in its own words. */
function ReaderLine({ reader, anySet }: { reader: JobAlertReader; anySet: boolean }) {
  if (reader.lastError) {
    return (
      <p className="mt-2 text-xs text-warn" data-testid="ny-alerts-reader">
        {`Knock could not read the alert mailbox: ${reader.lastError}. It tries again every hour.`}
      </p>
    );
  }
  if (!reader.lastReadAt && reader.emails === 0) {
    return anySet ? (
      <p className="mt-2 text-xs text-muted-foreground" data-testid="ny-alerts-reader">
        No alert email read yet. Knock reads the mailbox every hour.
      </p>
    ) : null;
  }
  const parts = [
    reader.lastReadAt ? `Mailbox read ${formatDayTime(reader.lastReadAt)}.` : 'Mailbox not read yet.',
    `${reader.emails} alert ${reader.emails === 1 ? 'email' : 'emails'}, ${reader.newPostings} ${reader.newPostings === 1 ? 'job' : 'jobs'} added to Jobs.`,
  ];
  if (reader.unparsed > 0) parts.push(`${reader.unparsed} ${reader.unparsed === 1 ? 'alert' : 'alerts'} Knock could not read.`);
  if (reader.waiting > 0) parts.push(`${reader.waiting} ${reader.waiting === 1 ? 'job waits' : 'jobs wait'} for a board Knock does not know.`);
  return (
    <p className="mt-2 text-xs text-muted-foreground" data-testid="ny-alerts-reader">
      {parts.join(' ')}
    </p>
  );
}

/** His tick or its Undo: the row moves at once, the list is read again when the write is in. */
function useMark() {
  const client = usePageClient('needs-you');
  const write = usePendingWrite();
  return (b: JobAlertBoard, set: boolean) =>
    write({
      id: `job-alert:${b.boardId}`,
      label: set ? 'Alert marked set' : 'Marked not set',
      afterCommit: set ? 'Alert marked set' : 'Marked not set',
      immediate: true,
      patches: [
        {
          key: queryKeys.jobAlerts,
          apply: (v: JobAlertsView) => {
            const boards = v.boards.map((x) => (x.boardId === b.boardId ? { ...x, setAt: set ? (x.setAt ?? new Date().toISOString().slice(0, 19) + 'Z') : null } : x));
            return { ...v, boards, setCount: boards.filter((x) => x.setAt !== null).length };
          },
        },
      ],
      commit: (o) => client.markJobAlert(b.boardId, set, o),
    });
}
