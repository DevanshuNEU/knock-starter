import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ApiError, pollMs, usePageClient } from '@/api';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useEdits, useEditsVersion } from '@/pending/edits';
import { ApplyTodayCard } from './apply-today';
import { BrokenCard } from './broken';
import { DraftsCard } from './drafts';
import { InterviewsCard } from './interviews';
import { Stage } from './parts';
import { RepliesCard } from './replies';
import { headline, loadToday, stripOf, type TodayData } from './data';
import { useTodaySource } from './source';
import './today.css';

/**
 * Today (2026-12-20, band-v2): Knock's main screen. One sentence answers his four questions in order (who replied,
 * is an interview coming, which drafts wait, is anything broken); a strip counts them; four cards hold the evidence,
 * and every button goes to the page that does the work. Apply today (job plan step 4) sits full width under the first
 * pair: the fitting jobs of the last 48 hours, ranked, with its own read. Nothing here approves, sends, skips or pauses
 * an email.
 */
export default function TodayPage() {
  const client = usePageClient('today');
  const source = useTodaySource();
  const edits = useEdits();
  const version = useEditsVersion(); // a draft with unsaved text is not ready to approve
  const query = useQuery({
    queryKey: ['today-screen', client.source, version],
    placeholderData: keepPreviousData,
    queryFn: () => loadToday(client, source, (id) => edits.get(id) !== undefined),
    refetchInterval: pollMs.default,
  });
  return (
    <div className="today">
      {query.isError ? (
        <TodayError error={query.error} retry={() => void query.refetch()} retrying={query.isFetching} />
      ) : query.data ? (
        <Board data={query.data} />
      ) : (
        <Loading />
      )}
    </div>
  );
}

/** The skeleton, on the same two columns, shown only after 250 ms so a fast load never flashes it. */
function Loading() {
  return (
    <div className="skel" role="status" aria-label="Loading Today">
      <Skeleton className="mb-4 h-7 w-3/5" />
      <div className="skel-board">
        <Skeleton className="h-[76px] rounded-[10px]" />
        <Skeleton className="h-[76px] rounded-[10px]" />
        <Skeleton className="h-60 rounded-[10px]" />
        <Skeleton className="h-60 rounded-[10px]" />
      </div>
    </div>
  );
}

/** What failed and how to fix it. No counts are shown rather than old ones. */
function TodayError({ error, retry, retrying }: { error: Error; retry: () => void; retrying: boolean }) {
  const network = error instanceof ApiError && error.code === 'network';
  return (
    <div className="errbox" role="alert">
      <h1>Today could not load.</h1>
      <p>
        {network
          ? `Knock did not answer at ${location.host}, so no counts are shown rather than old ones. Start Knock, then reload Today.`
          : `Knock answered with an error, so no counts are shown rather than old ones: ${error.message} Reload Today to try again.`}
      </p>
      <Button className="tbtn max-sm:min-h-11" onClick={retry} disabled={retrying}>
        {retrying ? 'Reloading' : 'Reload Today'}
      </Button>
    </div>
  );
}

export function Board({ data }: { data: TodayData }) {
  const { strong, rest } = headline(data);
  const s = stripOf(data);
  return (
    <>
      <h1 className="answer">
        <strong>{strong}</strong>
        {rest ? ` ${rest}` : null}
      </h1>
      <div className="board">
        <nav className="strip" aria-label="Today at a glance">
          <div className="sbox">
            <Stage area="reply" to="replies" {...s.reply} />
            <Stage area="iv" to="interviews" {...s.iv} />
          </div>
          <div className="sbox">
            <Stage area="draft" to="drafts" {...s.draft} />
            <Stage area={s.site.area} to="broken" n={s.site.n} label={s.site.label} sub={s.site.sub} />
          </div>
        </nav>
        <RepliesCard replies={data.replies} imports={data.imports} />
        <ApplyTodayCard />
        <InterviewsCard interviews={data.interviews} olderInterviews={data.olderInterviews} calls={data.calls} newCalls={data.newCalls} callChanges={data.callChanges} />
        <DraftsCard drafts={data.drafts} holds={data.holds} needsHoldEmail={data.needsHoldEmail} />
        <BrokenCard sites={data.sites} jobs={data.jobs} />
      </div>
    </>
  );
}
