import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import { AtSign, Check, ChevronDown, CircleAlert, TriangleAlert } from 'lucide-react';
import { ApiError, newRequestId, pollMs, queryKeys, usePageClient, type IsoTime, type PostPoll, type PostRow, type PostStatus, type PostsView } from '@/api';
import { PageHeader } from '@/components/page-header';
import { EmptyState, QueryState } from '@/components/state-views';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { formatSince } from '@/lib/format';
import { safeHref } from '@/lib/safe-href';
import { cn } from '@/lib/utils';
import { usePendingWrite, useViewQuery, type Patch } from '@/pending/pending';

/** A link drawn as on Jobs and Applied; every link here leaves Knock, so each opens in a new tab. */
const LINK =
  'rounded-sm underline decoration-foreground/30 underline-offset-3 outline-none hover:decoration-foreground focus-visible:ring-[3px] focus-visible:ring-ring/70';
const MARK: Record<Exclude<PostStatus, 'new'>, string> = { dm_sent: 'DM sent', emailed: 'Emailed', skipped: 'Skipped' };
const NOT_ADDED = 'The post was not added. Try again.';
/** A text longer than this is clamped to three lines with Show all. */
const LONG_TEXT = 220;

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** A website as a link: DMtheFounder sometimes gives the bare domain. */
function siteHref(website: string | null): string | undefined {
  if (!website) return undefined;
  return safeHref(/^https?:\/\//i.test(website) ? website : `https://${website}`);
}

function ageOf(row: PostRow, asOf: IsoTime): string {
  return row.postedAt ? `posted ${formatSince(row.postedAt, asOf)}` : `first seen ${formatSince(row.firstSeen, asOf)}`;
}

/** The view with one post's mark changed, for the patch that shows it before the server answers. */
function withStatus(view: PostsView, leadId: number, status: PostStatus): PostsView {
  const set = (r: PostRow): PostRow => (r.leadId === leadId ? { ...r, status, statusAt: status === 'new' ? null : view.asOf } : r);
  return { ...view, fit: view.fit.map(set), other: view.other.map(set) };
}

/** Skipped posts go to the end; the rest keep the API's order, newest first. */
function inOrder(rows: PostRow[]): PostRow[] {
  return [...rows.filter((r) => r.status !== 'skipped'), ...rows.filter((r) => r.status === 'skipped')];
}

/**
 * Posts (#341): founders' hiring posts from DMtheFounder and the X links he pastes. He reads the fit posts each
 * morning, opens the founder on X, sends a DM by hand and marks the post. Posts that do not fit his roles wait behind
 * Other posts, each with why.
 */
export default function PostsPage() {
  const client = usePageClient('posts');
  const query = useViewQuery(queryKeys.posts, () => client.posts(), { pollMs: pollMs.default });
  const write = usePendingWrite();
  const [added, setAdded] = useState<number | null>(null);
  const view = query.data;

  const mark = (row: PostRow, status: PostStatus) => {
    write({
      id: `post-mark:${row.leadId}:${status}`,
      label: status === 'new' ? 'Mark taken back' : MARK[status],
      afterCommit: status === 'new' ? 'Mark taken back' : MARK[status],
      patches: [{ key: queryKeys.posts, apply: (v: PostsView) => withStatus(v, row.leadId, status) } satisfies Patch<PostsView>],
      immediate: true,
      silent: true,
      commit: (o) => client.markPost(row.leadId, status, o),
    });
  };

  const fresh = view ? view.fit.filter((r) => r.status === 'new').length : 0;
  return (
    <div className="max-w-[960px] px-6 pt-5 pb-12">
      <PageHeader
        className="mb-4"
        title="Posts"
        summary={
          view ? (
            <>
              <p>
                {fresh > 0
                  ? `${plural(fresh, 'new post fits', 'new posts fit')} your roles. Open the founder on X, send your DM, then mark it.`
                  : 'Founders hiring on X. Open the founder, send your DM, then mark it.'}
              </p>
              <PollLine poll={view.poll} asOf={view.asOf} />
            </>
          ) : undefined
        }
      />
      <PasteBox view={view} onAdded={setAdded} />
      <QueryState query={query} skeleton={<Loading />} empty={null}>
        {(v) => <PostsBody view={v} added={added} onMark={mark} />}
      </QueryState>
    </div>
  );
}

/** DMtheFounder's last read: when, or plainly that it failed and what went wrong. */
function PollLine({ poll, asOf }: { poll: PostPoll | null; asOf: IsoTime }) {
  if (poll === null) return <p data-poll>DMtheFounder has not been read yet.</p>;
  const since = formatSince(poll.at, asOf);
  if (poll.ok) return <p data-poll>{`DMtheFounder checked ${since}`}</p>;
  const detail = poll.line.replace(/^leads:\s*/, '').replace(/^DMtheFounder read failed:\s*/, '').replace(/\.$/, '');
  return (
    <div data-poll className="flex items-start gap-1.5 text-bad">
      <CircleAlert aria-hidden className="mt-0.5 size-3.5 flex-none" />
      <div>
        <p className="font-medium">{`The last DMtheFounder read failed, ${since}.`}</p>
        <p>{`${detail}. Knock tries again every 30 minutes.`}</p>
      </div>
    </div>
  );
}

/** His paste of one X post link. Knock reads that one post; a link it cannot use comes back with the line to show. */
function PasteBox({ view, onAdded }: { view: PostsView | undefined; onAdded: (leadId: number) => void }) {
  const client = usePageClient('posts');
  const queryClient = useQueryClient();
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [line, setLine] = useState<{ tone: 'refused' | 'added'; text: string } | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const link = url.trim();
    if (link === '') {
      setLine({ tone: 'refused', text: 'Paste a link to one post on X.' });
      return;
    }
    setBusy(true);
    setLine(null);
    try {
      const row = await client.clipPost(link, { requestId: newRequestId() });
      const known = view !== undefined && [...view.fit, ...view.other].some((r) => r.leadId === row.leadId);
      setUrl('');
      setLine({ tone: 'added', text: known ? 'That post is already here.' : row.authorHandle ? `Added @${row.authorHandle}'s post.` : 'Added the post.' });
      onAdded(row.leadId);
    } catch (err) {
      setLine({ tone: 'refused', text: err instanceof ApiError ? err.message : NOT_ADDED });
    } finally {
      await queryClient.invalidateQueries({ queryKey: queryKeys.posts, exact: true });
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="mb-5 grid gap-1.5">
      <div className="flex gap-2">
        <Input
          type="url"
          inputMode="url"
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            if (line?.tone === 'refused') setLine(null);
          }}
          placeholder="Paste a link to a post on X"
          aria-label="Paste a link to a post on X"
          aria-invalid={line?.tone === 'refused' || undefined}
          aria-describedby={line ? 'posts-paste-line' : undefined}
          autoComplete="off"
          className="h-8 min-w-0 flex-1 sm:max-w-[28rem] max-sm:h-11"
        />
        <Button type="submit" variant="outline" size="sm" className="h-8 max-sm:h-11" disabled={busy}>
          {busy ? 'Adding post' : 'Add post'}
        </Button>
      </div>
      {line ? (
        <p id="posts-paste-line" role={line.tone === 'refused' ? 'alert' : 'status'} className={cn('text-[13px]', line.tone === 'refused' ? 'text-bad' : 'text-muted-foreground')}>
          {line.text}
        </p>
      ) : null}
    </form>
  );
}

function PostsBody({ view, added, onMark }: { view: PostsView; added: number | null; onMark: (row: PostRow, status: PostStatus) => void }) {
  const [otherOpen, setOtherOpen] = useState(false);
  const list = useRef<HTMLUListElement>(null);
  const rows = inOrder(view.fit);

  // A post he just pasted may sit far down (the list is by posting time): bring it into view.
  const present = added !== null && rows.some((r) => r.leadId === added);
  useEffect(() => {
    if (present) list.current?.querySelector(`[data-post="${added}"]`)?.scrollIntoView?.({ block: 'nearest' });
  }, [added, present]);

  return (
    <div className="grid gap-6">
      {rows.length === 0 ? (
        <EmptyState icon={AtSign} title={view.otherCount > 0 ? 'No posts fit your roles yet.' : 'No founder posts yet.'}>
          {view.otherCount > 0 ? 'The ones set aside are under Other posts, each with why.' : 'Knock reads DMtheFounder every 30 minutes. Paste a post from X to add one.'}
        </EmptyState>
      ) : (
        <ul ref={list} aria-label="Posts that fit" className="grid border-t">
          {rows.map((r) => (
            <PostItem key={r.leadId} row={r} asOf={view.asOf} just={r.leadId === added} onMark={onMark} />
          ))}
        </ul>
      )}

      {view.searches.length > 0 ? (
        <nav aria-labelledby="posts-searches" className="grid gap-1.5">
          <h2 id="posts-searches" className="text-sm font-semibold">
            Searches on X
          </h2>
          <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-[13px]">
            {view.searches.map((s) => {
              const href = safeHref(s.url);
              return href ? (
                <li key={s.label}>
                  <a href={href} target="_blank" rel="noopener noreferrer" className={LINK}>
                    {s.label}
                  </a>
                </li>
              ) : null;
            })}
          </ul>
        </nav>
      ) : null}

      {view.otherCount > 0 ? (
        <Collapsible open={otherOpen} onOpenChange={setOtherOpen} asChild>
          <section className="grid gap-2">
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="justify-self-start px-2 max-sm:h-11">
                <ChevronDown aria-hidden className={cn('transition-transform motion-reduce:transition-none', otherOpen && 'rotate-180')} />
                {`Other posts (${view.otherCount})`}
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="grid gap-2">
              <p className="text-[13px] text-muted-foreground">Posts that are not one of your roles or not in the US. Each says why.</p>
              <ul aria-label="Other posts" className="grid border-t">
                {view.other.map((r) => (
                  <PostItem key={r.leadId} row={r} asOf={view.asOf} just={false} onMark={onMark} />
                ))}
              </ul>
              {view.otherCount > view.other.length ? (
                <p className="text-[13px] text-muted-foreground">{`Showing the newest ${view.other.length} of ${view.otherCount}.`}</p>
              ) : null}
            </CollapsibleContent>
          </section>
        </Collapsible>
      ) : null}
    </div>
  );
}

function PostItem({ row, asOf, just, onMark }: { row: PostRow; asOf: IsoTime; just: boolean; onMark: (row: PostRow, status: PostStatus) => void }) {
  const skipped = row.status === 'skipped';
  const site = siteHref(row.companyWebsite);
  const postHref = safeHref(row.postUrl);
  const pageHref = row.source === 'dmtf' ? safeHref(row.url) : undefined;
  const who = [row.authorName, row.authorRole].filter(Boolean).join(', ');
  // A pasted post's title is its first line: the text under it starts after that, so the words are not said twice.
  const title = row.title.trim();
  const body = row.text.trim().startsWith(title) ? row.text.trim().slice(title.length).replace(/^[\s.,:;!?]+/, '') : row.text.trim();
  const showText = !skipped && body !== '';
  return (
    <li
      data-post={row.leadId}
      className={cn('grid items-start gap-x-6 gap-y-2 border-b py-3 text-[13px] sm:grid-cols-[minmax(0,1fr)_auto]', just && 'bg-muted/40')}
    >
      <div className="grid min-w-0 gap-1.5">
        <h2 className={cn('text-sm font-medium', skipped && 'text-muted-foreground')}>{row.title}</h2>
        <p className="flex flex-wrap gap-x-4 gap-y-0.5 text-muted-foreground">
          {row.authorHandle ? (
            <a href={`https://x.com/${encodeURIComponent(row.authorHandle)}`} target="_blank" rel="noopener noreferrer" className={cn(LINK, 'font-medium text-foreground')}>
              {`@${row.authorHandle}`}
            </a>
          ) : null}
          {who ? <span>{who}</span> : null}
          {row.companyName ? (
            site ? (
              <a href={site} target="_blank" rel="noopener noreferrer" className={cn(LINK, 'text-foreground')}>
                {row.companyName}
              </a>
            ) : (
              <span className="text-foreground">{row.companyName}</span>
            )
          ) : null}
          {row.companyId !== null ? (
            <Link to={`/companies/${row.companyId}`} className={LINK}>
              Knock knows this company
            </Link>
          ) : null}
          {row.location ? <span>{row.location}</span> : null}
          <span className="tabular-nums">{ageOf(row, asOf)}</span>
        </p>
        {showText ? <PostText text={body} /> : null}
        {(postHref || pageHref) && !skipped ? (
          <p className="flex flex-wrap gap-x-4 gap-y-0.5">
            {postHref ? (
              <a href={postHref} target="_blank" rel="noopener noreferrer" className={LINK}>
                Open post
              </a>
            ) : null}
            {pageHref ? (
              <a href={pageHref} target="_blank" rel="noopener noreferrer" className={LINK}>
                DMtheFounder page
              </a>
            ) : null}
          </p>
        ) : null}
        {row.warning && !skipped ? (
          <p className="flex items-start gap-1.5 text-xs text-warn">
            <TriangleAlert aria-hidden className="mt-px size-3.5 flex-none" />
            {row.warning}
          </p>
        ) : null}
        {row.verdict === 'other' ? <p className="text-xs text-muted-foreground">{row.why}</p> : null}
      </div>
      {row.status === 'new' ? (
        <div role="group" aria-label="Your mark" className="flex flex-wrap gap-1.5">
          <Button type="button" variant="secondary" size="sm" className="h-7 px-2.5 text-xs max-sm:h-11" onClick={() => onMark(row, 'dm_sent')}>
            DM sent
          </Button>
          <Button type="button" variant="outline" size="sm" className="h-7 px-2.5 text-xs max-sm:h-11" onClick={() => onMark(row, 'emailed')}>
            Emailed
          </Button>
          <Button type="button" variant="outline" size="sm" className="h-7 px-2.5 text-xs max-sm:h-11" onClick={() => onMark(row, 'skipped')}>
            Skip
          </Button>
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <p role="status" className="flex items-center gap-1.5 text-xs">
            {skipped ? null : <Check aria-hidden className="size-3.5 shrink-0 text-ok" />}
            {`${MARK[row.status]}${row.statusAt ? ` ${formatSince(row.statusAt, asOf)}` : ''}`}
          </p>
          <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs max-sm:h-11" onClick={() => onMark(row, 'new')}>
            Undo
          </Button>
        </div>
      )}
    </li>
  );
}

/** The post's words, three lines at first when it is long. */
function PostText({ text }: { text: string }) {
  const [all, setAll] = useState(false);
  const long = text.length > LONG_TEXT;
  return (
    <div className="grid max-w-[68ch] justify-items-start gap-0.5">
      <p className={cn('whitespace-pre-line text-foreground', long && !all && 'line-clamp-3')}>{text}</p>
      {long ? (
        <button type="button" className={cn(LINK, 'text-xs text-muted-foreground')} aria-expanded={all} onClick={() => setAll((a) => !a)}>
          {all ? 'Show less' : 'Show all'}
        </button>
      ) : null}
    </div>
  );
}

function Loading() {
  return (
    <div className="grid border-t" aria-busy role="status" aria-label="Loading the posts">
      {Array.from({ length: 4 }, (_, i) => (
        <div key={i} className="grid gap-2 border-b py-3">
          <Skeleton className="h-4 w-64" />
          <Skeleton className="h-3.5 w-[26rem] max-w-full" />
          <Skeleton className="h-3.5 w-[34rem] max-w-full" />
        </div>
      ))}
    </div>
  );
}
