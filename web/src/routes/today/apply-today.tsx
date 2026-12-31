import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Briefcase, Check } from 'lucide-react';
import { ApiError, pollMs, queryKeys, usePageClient, type Id } from '@/api';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useAnnounce } from '@/keyboard/hotkeys';
import { freehireTag } from '@/lib/format';
import { flipList } from '@/lib/list-motion';
import { safeHref } from '@/lib/safe-href';
import { usePendingWrite, useViewQuery } from '@/pending/pending';
import { dropPosting } from '../browse/cache';
import { applyKey, emptyWords, EVERIFY_SEARCH, everifyAsk, everifySaved, orderLine, postedExact, postedWords, resumePrompt, todayCount, visibleRows } from './apply';
import { ButtonLink, Card } from './parts';
import { useTodaySource, type ApplyRow, type ApplyTodayView, type EVerifyAnswer } from './source';

/** The Jobs page's marks (its pending passes and applications), laid over by a pending Mark applied here too. */
interface Marks { hidden: Id[]; done: Id[]; reached: Id[] }

/** How long "Copied" stays before the label comes back. */
const COPIED_MS = 1600;

/**
 * Apply today (job plan step 4): the fitting jobs of the last 48 hours, big companies first, then E-Verify or H-1B
 * history; five shown, the rest one click away. Each row copies a ready prompt for his resume pipeline (Knock cannot
 * run Claude) and marks the job applied with the Jobs page's own write: the row leaves at once, the count goes up, and
 * the toast offers Undo for the window. Its own read, so the rest of Today never waits on it or fails with it.
 */
export function ApplyTodayCard() {
  const client = usePageClient('today');
  const source = useTodaySource();
  const key = applyKey(client.source);
  const query = useViewQuery(key, () => source.applyToday(), { pollMs: pollMs.default });
  const view = query.data;
  return (
    <Card area="apply" id="apply" icon={Briefcase} title="Apply today" note={view ? <span className="num">{todayCount(view)}</span> : null}>
      {query.isError && !view ? (
        <ApplyError error={query.error} retry={() => void query.refetch()} retrying={query.isFetching} />
      ) : view ? (
        <ApplyList view={view} listKey={key} />
      ) : (
        <ApplyLoading />
      )}
    </Card>
  );
}

function ApplyLoading() {
  return (
    <div className="skel on-text" role="status" aria-label="Loading Apply today">
      {Array.from({ length: 3 }, (_, i) => (
        <div key={i} className="grid gap-2 py-2">
          <Skeleton className="h-4 w-3/5" />
          <Skeleton className="h-3.5 w-2/5" />
        </div>
      ))}
    </div>
  );
}

/** What failed, why, and the one thing to do. The rest of Today stays: only this card could not read its list. */
function ApplyError({ error, retry, retrying }: { error: Error; retry: () => void; retrying: boolean }) {
  const network = error instanceof ApiError && error.code === 'network';
  return (
    <div className="on-text bottom" role="alert">
      <p className="lead">Apply today could not load.</p>
      <p className="muted">
        {network
          ? `Knock did not answer at ${location.host}, so no jobs are shown rather than old ones. Start Knock, then reload the list.`
          : `Knock answered with an error, so no jobs are shown rather than old ones: ${error.message} Reload the list to try again.`}
      </p>
      <Button size="sm" variant="outline" className="tbtn" onClick={retry} disabled={retrying}>
        {retrying ? 'Reloading' : 'Reload the list'}
      </Button>
    </div>
  );
}

function ApplyList({ view, listKey }: { view: ApplyTodayView; listKey: readonly unknown[] }) {
  const client = usePageClient('today');
  const queryClient = useQueryClient();
  const announce = useAnnounce();
  const write = usePendingWrite();
  const [open, setOpen] = useState(false);
  const focusAfter = useRef<Id | 'heading' | null>(null); // where focus goes once the row he answered has left
  const motion = useRef(false); // set by his click, so only a change he caused moves rows
  const list = useRef<HTMLOListElement>(null);
  const { rows, more } = visibleRows(view.rows, open);

  // After every render: rows he made leave or arrive move (nothing else does), and focus follows a row that left.
  useLayoutEffect(() => {
    flipList(list.current, motion.current);
    motion.current = false;
    const next = focusAfter.current;
    if (next === null) return;
    focusAfter.current = null;
    const target = next === 'heading'
      ? document.getElementById('apply-title')
      : list.current?.querySelector<HTMLElement>(`[data-posting="${next}"] [data-mark]`);
    target?.focus({ preventScroll: true });
  });

  const markApplied = (row: ApplyRow) => {
    const id = row.postingId;
    const i = rows.findIndex((r) => r.postingId === id);
    // Focus goes to the next row's Mark applied (else the one above, else the card's title), never to the page.
    focusAfter.current = (rows[i + 1] ?? rows[i - 1])?.postingId ?? 'heading';
    motion.current = true;
    announce(`Saved to Applied. ${row.title} is off the list.`);
    write({
      id: `job-applied:${id}`,
      label: 'Saved to Applied.',
      afterCommit: 'Saved to Applied.',
      patches: [
        { key: listKey, apply: (v: ApplyTodayView) => ({ ...v, rows: v.rows.filter((r) => r.postingId !== id), appliedToday: v.appliedToday + 1 }) },
        { key: queryKeys.jobsMarks, apply: (m: Marks) => ({ ...m, hidden: [...m.hidden, id] }) },
      ],
      commit: (o) =>
        client.markApplied(id, o).then(() => {
          dropPosting(queryClient, id);
          void queryClient.invalidateQueries({ queryKey: listKey });
          void queryClient.invalidateQueries({ queryKey: queryKeys.applied });
          void queryClient.invalidateQueries({ queryKey: queryKeys.shell });
          void queryClient.invalidateQueries({ queryKey: queryKeys.jobsAll });
        }),
    });
  };

  if (view.rows.length === 0) {
    const words = emptyWords(view.appliedToday);
    return (
      <div className="on-text empty">
        <p className="lead">{words.title}</p>
        <p className="muted">{words.body}</p>
        <div><ButtonLink to="/browse">Open Jobs</ButtonLink></div>
        {view.h1bKnown ? null : <NoH1b />}
      </div>
    );
  }

  return (
    <>
      <ol className="rows apply-list" ref={list} aria-label="Jobs to apply to">
        {rows.map((r, i) => (
          <JobRow key={r.postingId} row={r} n={i + 1} asOf={view.asOf} primary={i === 0} listKey={listKey} onApplied={() => markApplied(r)} />
        ))}
      </ol>
      <div className="on-text ruled bottom">
        <p className="endline">
          <span>{orderLine(view.rows.length)}</span>
          {more > 0 ? (
            <button
              type="button"
              className="tlink"
              aria-expanded={open}
              onClick={() => {
                motion.current = true;
                setOpen((v) => !v);
              }}
            >
              {open ? 'Show fewer' : `Show ${more} more`}
            </button>
          ) : (
            <Link className="tlink" to="/browse">Open Jobs</Link>
          )}
        </p>
        {view.h1bKnown ? null : <NoH1b />}
      </div>
    </>
  );
}

function NoH1b() {
  return (
    <p className="endline"><span>The H-1B list is not built yet, so H-1B history does not rank this list. Big companies and E-Verify still do.</span></p>
  );
}

function JobRow({ row, n, asOf, primary, listKey, onApplied }: { row: ApplyRow; n: number; asOf: string; primary: boolean; listKey: readonly unknown[]; onApplied: () => void }) {
  const href = safeHref(row.url);
  const [fallback, setFallback] = useState<string | null>(null);
  const [asking, setAsking] = useState<{ copied: boolean } | null>(null);
  const unknown = row.everify == null;
  const freehire = freehireTag(row.freehireSeenAt, asOf);
  const checkEverify = () => {
    // The search cannot be opened on a name, so the name goes to the clipboard while the link opens the search.
    setAsking({ copied: false });
    navigator.clipboard?.writeText(row.companyName).then(() => setAsking((a) => (a ? { copied: true } : a)), () => undefined);
  };
  const where = `${row.title} at ${row.companyName}`;
  return (
    <li className="apply" data-posting={row.postingId}>
      <span className="rk num" aria-hidden>{n}</span>
      <div className="job">
        {href ? (
          <a className="ttl" href={href} target="_blank" rel="noopener noreferrer">{row.title}</a>
        ) : (
          <span className="ttl">{row.title}</span>
        )}
        <span className="co">{row.companyName}</span>
      </div>
      <div className="why-row">
        <span className="fact">{row.fact}</span>
        <time dateTime={row.listAt} title={postedExact(row)}>{postedWords(row, asOf)}</time>
        {freehire ? <span className="src">{freehire}</span> : null}
        {unknown ? (
          <a className="tlink ev-check" href={EVERIFY_SEARCH} target="_blank" rel="noopener noreferrer"
            aria-label={`Check E-Verify for ${row.companyName}, opens the public search`} onClick={checkEverify}>
            Check E-Verify
          </a>
        ) : null}
      </div>
      <div className="act">
        <CopyPrompt text={resumePrompt(row)} primary={primary} label={`Copy resume prompt for ${where}`} onFail={setFallback} />
        <Button type="button" size="sm" variant="outline" className="tbtn" data-mark aria-label={`Mark applied, ${where}`} onClick={onApplied}>
          Mark applied
        </Button>
      </div>
      {fallback !== null ? <CopyFallback text={fallback} close={() => setFallback(null)} /> : null}
      {unknown && asking ? <EVerifyAsk row={row} copied={asking.copied} listKey={listKey} close={() => setAsking(null)} /> : null}
    </li>
  );
}

/**
 * After Check E-Verify (job plan step 7): he looks at the public search and records what it shows, once. His answer is
 * stored on the company; the list reads again, so an enrolled company moves up with "E-Verify enrolled" as its fact.
 */
function EVerifyAsk({ row, copied, listKey, close }: { row: ApplyRow; copied: boolean; listKey: readonly unknown[]; close: () => void }) {
  const source = useTodaySource();
  const cache = useQueryClient();
  const announce = useAnnounce();
  const save = useMutation({
    mutationFn: (value: EVerifyAnswer) => {
      if (!source.recordEverify) throw new Error('This view cannot save an answer.');
      return source.recordEverify(row.companyId, value);
    },
    onSuccess: (_, value) => {
      announce(everifySaved(row.companyName, value));
      void cache.invalidateQueries({ queryKey: listKey });
    },
  });
  const busy = save.isPending;
  return (
    <div className="ev-ask" role="group" aria-label={`E-Verify for ${row.companyName}`}>
      <p>{everifyAsk(row.companyName, copied)}</p>
      <div className="ev-act">
        <Button type="button" size="sm" variant="outline" className="tbtn" disabled={busy} onClick={() => save.mutate('enrolled')}>
          {busy && save.variables === 'enrolled' ? 'Saving' : 'Mark enrolled'}
        </Button>
        <Button type="button" size="sm" variant="outline" className="tbtn" disabled={busy} onClick={() => save.mutate('not_enrolled')}>
          {busy && save.variables === 'not_enrolled' ? 'Saving' : 'Mark not enrolled'}
        </Button>
        <button type="button" className="tlink" disabled={busy} onClick={close}>Close</button>
      </div>
      {save.isError ? (
        <p role="alert" className="err">{`Knock could not save that: ${save.error.message} Reload Today and record it again.`}</p>
      ) : null}
    </div>
  );
}

/**
 * The build button (a "Copy prompt" button): it copies the prompt and says "Copied" in its
 * own place for a moment, both labels in one grid cell so the width never moves. When the browser refuses the clipboard,
 * the row shows the prompt selected so he can copy it by hand.
 */
function CopyPrompt({ text, primary, label, onFail }: { text: string; primary: boolean; label: string; onFail: (text: string) => void }) {
  const announce = useAnnounce();
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), COPIED_MS);
    return () => clearTimeout(t);
  }, [copied]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      onFail(text);
      return;
    }
    setCopied(true);
    announce('Copied. Paste it in a chat to build the resume.');
  };
  return (
    <Button
      type="button"
      size="sm"
      variant={primary ? 'default' : 'outline'}
      className="tbtn copy"
      data-copied={copied ? 'true' : undefined}
      aria-label={label}
      title="Copies a ready prompt; paste it in a chat and your resume pipeline builds the resume"
      onClick={() => void copy()}
    >
      <span className="lbl-rest">Copy resume prompt</span>
      <span className="lbl-done" aria-hidden><Check size={14} aria-hidden />Copied</span>
    </Button>
  );
}

function CopyFallback({ text, close }: { text: string; close: () => void }) {
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    box.current?.focus({ preventScroll: true });
    box.current?.select();
  }, []);
  return (
    <div className="copy-fallback" role="group" aria-label="Copying did not work">
      <p>Copying did not work. Select the text below and copy it.</p>
      <textarea ref={box} readOnly rows={5} value={text} aria-label="The prompt to copy" />
      <button type="button" className="tlink" onClick={close}>Close</button>
    </div>
  );
}
