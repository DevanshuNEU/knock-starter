import { useState } from 'react';
import { Link } from 'react-router';
import { CalendarDays } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { newRequestId, usePageClient } from '@/api';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Card } from './parts';
import { formatClockTime } from '@/lib/format';
import { plural, prepOf, shortDate, shortDay, type InterviewRow, type TodayData } from './data';
import { useTodaySource, type CallAction, type CallRow } from './source';
import { CallChanges } from './call-changes';

const VAULT_FOLDER = 'interview-prep/companies';

/**
 * Question 2: is an interview coming, and what does he prep. First the calls Knock read from his mail, each waiting for
 * his Keep or Not a call; then one column per company interviewing this month or with a call ahead; then one row at the
 * bottom with his first calls by channel, so he sees which channel brings calls.
 */
export function InterviewsCard({ interviews, olderInterviews, calls, newCalls = [], callChanges }: Pick<TodayData, 'interviews' | 'olderInterviews' | 'calls' | 'callChanges'> & { newCalls?: TodayData['newCalls'] }) {
  const note = olderInterviews > 0 ? (
    <>
      {`${plural(olderInterviews, 'older entry', 'older entries')} ${olderInterviews === 1 ? 'is' : 'are'} on the `}
      <Link className="tlink" to="/done">Done page</Link>
    </>
  ) : null;
  return (
    <Card area="iv" id="interviews" icon={CalendarDays} title="Interview prep" note={note}>
      {newCalls === null ? (
        <p className="why" role="alert">Knock could not read the calls in your mail. Reload Today to try again.</p>
      ) : newCalls.length > 0 ? (
        <ul className="rows" aria-label="New calls from your mail">
          {newCalls.map((c, i) => <NewCall key={c.callId} c={c} first={i === 0} />)}
        </ul>
      ) : null}
      <CallChanges changes={callChanges} lead={!newCalls?.length} />
      {interviews === null ? (
        <p className="why" role="alert">Knock could not read the saved interview dates. Reload Today to try again.</p>
      ) : interviews.length === 0 ? (
        <p className="why">No interviews this month. Marking a company as interviewing adds it here with its prep.</p>
      ) : (
        <div className="ivgrid">
          {interviews.map((c, i) => <Company key={c.companyId} c={c} first={i === 0 && !newCalls?.length && !callChanges?.length} />)}
        </div>
      )}
      <CallsRow calls={calls} />
    </Card>
  );
}

/** First calls by channel, one per company: all time per channel, this week beside any that had one, totals on the right line. */
export function CallsRow({ calls }: Pick<TodayData, 'calls'>) {
  if (calls.allTime === 0) {
    return (
      <div className="on-text ruled bottom calls">
        <p className="endline"><span>No first calls recorded yet.</span></p>
      </div>
    );
  }
  return (
    <div className="on-text ruled bottom calls" role="group" aria-label="First calls by channel">
      <p className="endline">
        <span className="calls-title">First calls by channel</span>
        <span className="calls-total num">{`${calls.allTime} in all, ${calls.week === 0 ? 'none' : calls.week} this week`}</span>
      </p>
      <ul className="calls-list">
        {calls.channels.map((c) => (
          <li key={c.channel} className={c.allTime === 0 ? 'none' : undefined}>
            {`${c.label} `}
            <span className="num">{c.allTime}</span>
            {c.week > 0 ? <span className="wk">{`, ${c.week} this week`}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function whenLine(c: InterviewRow): string {
  const parts = c.since ? [`Since ${shortDay(c.since)}`] : [];
  if (c.round) parts.push(c.round);
  parts.push(c.nextOn ? `next ${shortDate(c.nextOn)}${c.nextAt ? ` at ${clock(c.nextAt)}` : ''}` : 'no date set');
  const text = parts.join(', ');
  return `${text[0]!.toUpperCase()}${text.slice(1)}.`;
}

/** "11:30am": a call's time in New York, as his calendar says it. */
function clock(at: string): string {
  const [h, m] = formatClockTime(at).split(':').map(Number) as [number, number];
  return `${h % 12 || 12}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'am' : 'pm'}`;
}

/** One call Knock read from his mail: what it is, when, and his two choices. Keep adds it to his interview record. */
function NewCall({ c, first }: { c: CallRow; first: boolean }) {
  const source = useTodaySource();
  const cache = useQueryClient();
  const decide = useMutation({
    mutationFn: (action: CallAction) => {
      if (!source.decideCall) throw new Error('This view cannot save a choice.');
      return source.decideCall(c.callId, action, c.revision);
    },
    onSuccess: () => cache.invalidateQueries(),
  });
  const busy = decide.isPending;
  const detail = [c.signalLabel, c.channelLabel.toLowerCase(), c.stageLabel.toLowerCase()].join(', ');
  return (
    <li className="newcall">
      <span className="dot" aria-hidden />
      <p className="what">
        {'New call: '}
        <span className="co">{c.companyName}</span>
        {`, ${c.callAt ? c.when : 'no date in the mail'}`}
      </p>
      <p className="detail">{`${detail}.`}</p>
      <div className="act">
        <Button size="sm" variant={first ? 'default' : 'outline'} className="tbtn" disabled={busy}
          aria-label={`Keep the call with ${c.companyName}`} onClick={() => decide.mutate('keep')}>
          {busy && decide.variables === 'keep' ? 'Keeping' : 'Keep'}
        </Button>
        <button type="button" className="tlink" disabled={busy} aria-label={`${c.companyName} is not a call`}
          onClick={() => decide.mutate('dismiss')}>
          {busy && decide.variables === 'dismiss' ? 'Putting it away' : 'Not a call'}
        </button>
      </div>
      {decide.isError ? (
        <p role="alert" className="detail err">{`Knock could not save that: ${decide.error.message} Reload Today and choose again.`}</p>
      ) : null}
    </li>
  );
}

function Company({ c, first }: { c: InterviewRow; first: boolean }) {
  const source = useTodaySource();
  const prep = useQuery({ queryKey: ['today-prep', c.folder], queryFn: () => source.prepFiles(c.folder).then(prepOf), retry: false });
  const file = prep.data?.rows[0]?.name ?? 'brief.md';
  const href = `obsidian://open?vault=owner&file=${encodeURIComponent(`${VAULT_FOLDER}/${c.folder}/${file}`)}`;
  return (
    <div className="ivc">
      <div className="ivhead">
        <h3>{c.name}</h3>
        {c.nextOn ? null : <AddDate c={c} />}
      </div>
      <p className="when">{whenLine(c)}</p>
      <ul className="prep" aria-label={`${c.name} prep`}>
        {prep.isPending ? <li className="none">Reading the prep folder</li> : null}
        {prep.isError ? <li className="none">No prep folder yet</li> : null}
        {prep.data?.rows.map((row) => (
          <li key={row.name}>
            {row.label}
            <span className="d">{shortDay(row.at)}</span>
          </li>
        ))}
        {prep.data ? (
          prep.data.lastRun ? (
            <li>
              {plural(prep.data.runs, 'practice run')}
              <span className="d">{`last ${shortDay(prep.data.lastRun)}`}</span>
            </li>
          ) : (
            <li className="none">No practice run yet</li>
          )
        ) : null}
      </ul>
      <Button asChild size="sm" variant={first ? 'default' : 'outline'} className="tbtn">
        <a href={href}>{`Open ${c.name} prep`}</a>
      </Button>
    </div>
  );
}

/** Add date: the existing interview details write, with the round he already gave kept as it is. */
function AddDate({ c }: { c: InterviewRow }) {
  const client = usePageClient('today');
  const cache = useQueryClient();
  const [open, setOpen] = useState(false);
  const save = useMutation({
    mutationFn: (nextOn: string) => client.saveInterviewDetails(c.folder, { round: c.round ?? '', nextOn, skip: false }, { requestId: newRequestId() }),
    onSuccess: async () => {
      setOpen(false);
      await cache.invalidateQueries();
    },
  });
  const field = `next-${c.companyId}`;
  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) save.reset(); }}>
      <DialogTrigger className="tlink" aria-label={`Add a date for ${c.name}`}>Add date</DialogTrigger>
      <DialogContent>
        <DialogTitle>{`Next interview at ${c.name}`}</DialogTitle>
        <DialogDescription>The date shows on Today once it is saved.</DialogDescription>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate(String(new FormData(e.currentTarget).get('date')));
          }}
        >
          <div className="grid gap-2">
            <Label htmlFor={field}>Date</Label>
            <Input id={field} type="date" name="date" required />
          </div>
          {save.isError ? <p role="alert" className="text-sm text-bad">{save.error.message}</p> : null}
          <Button type="submit" className="justify-self-start max-sm:min-h-11" disabled={save.isPending}>
            {save.isPending ? 'Saving' : 'Save date'}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
