import { useRef, useState, type FormEvent } from 'react';
import { useLocation } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { ChevronDown, ExternalLink, Link2Off } from 'lucide-react';
import {
  ApiError,
  newRequestId,
  queryKeys,
  usePageClient,
  type BoardGiven,
  type Id,
  type MovedAnswer,
  type MovedAnswered,
  type ReviewItem,
} from '@/api';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatDay } from '@/lib/format';
import { safeHref } from '@/lib/safe-href';
import { cn } from '@/lib/utils';

/** How many companies the open group lists before "Show all": the ones that gave the most fitting jobs come first. */
export const FIRST_ROWS = 25;

const ANCHOR = 'moved-boards';
// On a phone every control here is 44px tall; on a desktop it keeps the page's own size.
const TAP = 'max-sm:h-11';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** The companies that cost the most come first, then by name, so the list reads the same on every load. */
// eslint-disable-next-line react-refresh/only-export-components
export function byCost(items: ReviewItem[]): ReviewItem[] {
  return [...items].sort(
    (a, b) => (b.moved?.fittingPerMonth ?? 0) - (a.moved?.fittingPerMonth ?? 0) || a.company.name.localeCompare(b.company.name),
  );
}

const cost = (n: number) => (n === 0 ? 'No fitting jobs in its last month' : `${plural(n, 'fitting job')} a month`);

/** "jobs.ashbyhq.com/kestrelwave": the address without its scheme, so the line stays short. */
const bare = (url: string) => url.replace(/^https?:\/\//i, '').replace(/\/$/, '');

/** The toast for each answer: four words at most. */
function toastFor(done: MovedAnswered): string {
  switch (done.result) {
    case 'board':
      return 'Board saved';
    case 'watched':
      return 'Careers page saved';
    case 'merge':
      return 'Merge question raised';
    case 'stopped':
      return 'Board stopped';
    default:
      return done.backOn ? `Back on ${formatDay(done.backOn)}` : 'Asked again later';
  }
}

/** What a link he gave became, in his words, with the counts once Knock read it. */
// eslint-disable-next-line react-refresh/only-export-components
export function givenWords(g: BoardGiven): string {
  const board = g.system && g.token ? `${g.system} board ${g.token}` : 'Board';
  switch (g.state) {
    case 'read':
      return `${board}: ${plural(g.openJobs ?? 0, 'open job')}, ${g.fitting ?? 0} fit you.`;
    case 'waiting':
      return `${board} saved. Knock reads it on the next board read.`;
    case 'failed':
      return `${board} saved, but its first read failed. Check the link on the company page.`;
    case 'no_reader':
      return `${board} saved. Knock cannot read ${g.system ?? 'this kind of'} boards yet, so it watches the page.`;
    case 'merge':
      return `${board} already belongs to another company. A merge question is open in Needs you.`;
    default:
      return 'Careers page saved. It names no board Knock reads, so Knock watches it for changes.';
  }
}

type Answer = (item: ReviewItem, answer: MovedAnswer) => Promise<string | null>;

function ExternalA({ href, children }: { href: string | null; children: string }) {
  const safe = safeHref(href);
  if (!safe) return null;
  return (
    <a
      className="inline-flex min-h-6 items-center gap-1 text-foreground underline decoration-foreground/30 underline-offset-2 transition-colors hover:decoration-foreground"
      href={safe}
      target="_blank"
      rel="noreferrer"
    >
      {children}
      <ExternalLink aria-hidden className="size-3" />
    </a>
  );
}

/**
 * One company whose board address stopped working: the cost, each dead board with what went wrong and what a check
 * by hand found, where to look, then his three answers. The link field is the main one; Stopped asks once more.
 */
function MovedRow({ item, onAnswer }: { item: ReviewItem; onAnswer: Answer }) {
  const moved = item.moved;
  const [link, setLink] = useState('');
  const [stopping, setStopping] = useState(false);
  const [said, setSaid] = useState('');
  const [pending, setPending] = useState<MovedAnswer['answer'] | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!moved) return null;
  const id = `moved-${item.id}`;

  const send = async (answer: MovedAnswer) => {
    if (pending) return;
    setPending(answer.answer);
    setError(null);
    const failed = await onAnswer(item, answer);
    setPending(null);
    if (failed) setError(failed);
  };
  const submitLink = (e: FormEvent) => {
    e.preventDefault();
    if (link.trim() === '') {
      setError("Paste the company's careers link first, for example https://jobs.ashbyhq.com/company.");
      return;
    }
    void send({ answer: 'link', url: link.trim() });
  };

  return (
    <article aria-labelledby={`${id}-name`} className="grid grid-cols-[20px_minmax(0,1fr)] gap-x-3 gap-y-2 border-b px-4 py-3.5 last:border-b-0">
      <Link2Off aria-hidden className="mt-0.5 size-4 text-warn" />
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h4 id={`${id}-name`} className="font-semibold">
          {item.company.name}
        </h4>
        <span className={cn('text-xs tabular-nums', moved.fittingPerMonth > 0 ? 'font-medium text-foreground' : 'text-muted-foreground')}>
          {cost(moved.fittingPerMonth)}
        </span>
      </div>
      <div className="col-start-2 grid gap-1.5 text-[13px]">
        <ul className="grid gap-1.5">
          {moved.boards.map((b) => (
            <li key={b.boardId}>
              <p>
                {`${b.system} board `}
                <span className="break-all text-muted-foreground">{b.address ? bare(b.address) : b.token}</span>
                {`, out since ${formatDay(b.outSince)}. ${b.error}`}
              </p>
              {b.found ? <p className="text-muted-foreground">{`Checked by hand: ${b.found}`}</p> : null}
            </li>
          ))}
        </ul>
        <p className="flex flex-wrap gap-x-4 text-xs">
          <ExternalA href={moved.site}>Open the company site</ExternalA>
          <ExternalA href={moved.search}>Search for its careers page</ExternalA>
        </p>
        <form onSubmit={submitLink} aria-label={`New careers link for ${item.company.name}`} className="mt-1 flex flex-wrap items-end gap-2">
          <div className="grid min-w-0 flex-1 basis-64 gap-1.5">
            <Label htmlFor={`${id}-link`} className="text-xs">
              New careers link
            </Label>
            <Input
              id={`${id}-link`}
              className={TAP}
              type="text"
              inputMode="url"
              spellCheck={false}
              autoComplete="off"
              placeholder="https://jobs.ashbyhq.com/company"
              value={link}
              aria-invalid={error !== null && !stopping}
              aria-describedby={error ? `${id}-error` : undefined}
              onChange={(e) => setLink(e.target.value)}
            />
          </div>
          <Button type="submit" className={TAP} disabled={pending !== null}>
            {pending === 'link' ? 'Checking link' : 'Use this link'}
          </Button>
          {!stopping ? (
            <>
              <Button type="button" variant="outline" className={TAP} disabled={pending !== null} onClick={() => {
                  setError(null);
                  setStopping(true);
                }}>
                Stopped hiring or closed
              </Button>
              <Button
                type="button"
                variant="ghost"
                className={cn(TAP, 'text-muted-foreground hover:text-foreground')}
                disabled={pending !== null}
                title="Comes back in 30 days"
                onClick={() => void send({ answer: 'not_now' })}
              >
                Not now
              </Button>
            </>
          ) : null}
        </form>
        {stopping ? (
          <div className="grid gap-2 rounded-md border bg-card p-3">
            <p>Knock stops reading this board and keeps its record. Nothing is deleted.</p>
            <div className="flex flex-wrap items-end gap-2">
              <div className="grid min-w-0 flex-1 basis-64 gap-1.5">
                <Label htmlFor={`${id}-said`} className="text-xs">
                  What you saw (optional)
                </Label>
                <Input id={`${id}-said`} className={TAP} autoFocus maxLength={500} placeholder="Acquired by another company" value={said} onChange={(e) => setSaid(e.target.value)} />
              </div>
              <Button type="button" className={TAP} disabled={pending !== null} onClick={() => void send({ answer: 'stopped', said: said.trim() })}>
                {pending === 'stopped' ? 'Stopping board' : 'Stop the board'}
              </Button>
              <Button type="button" variant="ghost" className={TAP} disabled={pending !== null} onClick={() => {
                  setError(null);
                  setStopping(false);
                }}>
                Cancel
              </Button>
            </div>
          </div>
        ) : null}
        {error ? (
          <p id={`${id}-error`} role="alert" className="text-xs text-bad">
            {error}
          </p>
        ) : null}
      </div>
    </article>
  );
}

/** The links he gave this week and what each became, so a pasted link's first read shows up here. */
function Given({ rows }: { rows: BoardGiven[] }) {
  return (
    <section aria-labelledby="ny-moved-given" className="mb-3">
      <h3 id="ny-moved-given" className="mt-4 mb-2 text-sm font-medium text-muted-foreground">
        Links you gave this week <span className="tabular-nums">{rows.length}</span>
      </h3>
      <Card className="gap-0 overflow-hidden py-0">
        <ul>
          {rows.map((g) => (
            <li key={g.reviewId} className="grid gap-0.5 border-b px-4 py-2.5 text-[13px] last:border-b-0">
              <p>
                <b className="font-semibold">{g.company}</b>{' '}
                <span className={cn(g.state === 'failed' ? 'text-warn' : g.state === 'read' ? 'text-foreground' : 'text-muted-foreground')}>
                  {givenWords(g)}
                </span>
              </p>
              <p className="text-xs break-all text-muted-foreground">{`${formatDay(g.at)}, ${bare(g.url)}`}</p>
            </li>
          ))}
        </ul>
      </Card>
    </section>
  );
}

/**
 * Job boards that moved (Dec 22): one item per company whose board address stopped working. His to answer, never red
 * and never counted in the sidebar, so the group is collapsed under its count and stays out of the j and k list. Open,
 * it lists the companies that cost the most first, the first 25, then Show all.
 */
export function MovedBoards({ items, given }: { items: ReviewItem[]; given: BoardGiven[] }) {
  // A link to Needs you#moved-boards (the Broken card on Today, say) opens the group.
  const { hash } = useLocation();
  const [open, setOpen] = useState(hash === `#${ANCHOR}`);
  const [all, setAll] = useState(false);
  const [seenHash, setSeenHash] = useState(hash);
  if (hash !== seenHash) {
    setSeenHash(hash);
    if (hash === `#${ANCHOR}`) setOpen(true);
  }
  const client = usePageClient('needs-you');
  const queryClient = useQueryClient();
  const inFlight = useRef(new Set<Id>());
  const rows = byCost(items);
  const shown = all ? rows : rows.slice(0, FIRST_ROWS);
  const costly = rows.filter((r) => (r.moved?.fittingPerMonth ?? 0) > 0).length;

  const answer: Answer = async (item, a) => {
    if (inFlight.current.has(item.id)) return null;
    inFlight.current.add(item.id);
    try {
      const done = await client.answerMoved(item.id, a, item.revision, { requestId: newRequestId() });
      toast(toastFor(done));
      await Promise.all([queryKeys.needsYou, queryKeys.shell].map((queryKey) => queryClient.invalidateQueries({ queryKey, exact: true })));
      return null;
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        await queryClient.invalidateQueries({ queryKey: queryKeys.needsYou, exact: true });
      }
      return err instanceof ApiError ? err.message : 'The answer did not go through. Nothing was saved. Try again.';
    } finally {
      inFlight.current.delete(item.id);
    }
  };

  if (rows.length === 0 && given.length === 0) return null;
  return (
    <Collapsible open={open} onOpenChange={setOpen} asChild>
      <section id={ANCHOR} aria-labelledby="ny-moved" className="scroll-mt-4">
        <div className="mt-6 mb-2 flex items-center gap-2">
          <h2 id="ny-moved" className="text-sm font-semibold">
            Job boards that moved <span className="font-normal text-muted-foreground tabular-nums">{rows.length}</span>
          </h2>
          <div className="ml-auto">
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className={TAP}>
                <ChevronDown aria-hidden className={cn('transition-transform motion-reduce:transition-none', open && 'rotate-180')} />
                {open ? 'Hide boards' : 'Show boards'}
              </Button>
            </CollapsibleTrigger>
          </div>
        </div>
        <p className="mb-2 text-xs text-muted-foreground">
          {rows.length === 0
            ? 'Every board you were asked about has an answer. Knock asks again if a board address stops working.'
            : `These companies' board addresses stopped working, so Knock reads none of their jobs. ${costly} of the ${rows.length} gave fitting jobs before. Paste the new careers link and Knock reads it.`}
        </p>
        <CollapsibleContent>
          {given.length > 0 ? <Given rows={given} /> : null}
          {rows.length > 0 ? (
            <>
              <Card className="gap-0 overflow-hidden py-0">
                {shown.map((r) => (
                  <MovedRow key={r.id} item={r} onAnswer={answer} />
                ))}
              </Card>
              {rows.length > shown.length ? (
                <Button type="button" variant="ghost" size="sm" className={cn(TAP, 'mt-2')} onClick={() => setAll(true)}>
                  {`Show all ${rows.length}`}
                </Button>
              ) : null}
            </>
          ) : null}
        </CollapsibleContent>
      </section>
    </Collapsible>
  );
}
