import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { newRequestId, usePageClient, type ReplyKind } from '@/api';
import { useEffect, useRef, useState, type MutableRefObject, type Ref } from 'react';
import { ArrowRight, ChevronDown, Inbox, OctagonAlert, Reply, Search } from 'lucide-react';
import type { Id, IsoTime, OutboxCounts, OutboxGroup, OutboxItem, OutboxView } from '@/api';
import { EmptyState } from '@/components/state-views';
import { VirtualRows, type RowScrollers } from '@/components/virtual-rows';
import { StatusBadge } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { Button } from '@/components/ui/button';
import { Kbd } from '@/components/ui/kbd';
import { useAnnounce, useHotkeys, useLiveSelection } from '@/keyboard/hotkeys';
import { useEdits, useEditsVersion } from '@/pending/edits';
import { ageDays, formatCount, formatDay, formatDueDay, formatLocalTime, formatSendDay } from '@/lib/format';
import { FOLLOWUP_COUNT } from '@/lib/followups';
import { ApproveBatchDialog } from './approve-batch-dialog';
import { ApproveRunStrip } from './approve-run-strip';
import { approvableDrafts, cleanDrafts, heldBack, heldBackText, splitText } from './approve-batch';
import { byKey, isBlocked, slotOf, type Slot } from './outbox-order';
import { useApproveBatch } from './use-approve-batch';
import { useApproveRun } from './use-approve-run';
import { useStableOrder } from '@/lib/stable-order';
import { messageStatus, touchStatus, type Status } from '@/lib/status';
import { cn } from '@/lib/utils';

/** Spec 5.3, "List groups, in order". */
const GROUPS: { group: OutboxGroup; label: string }[] = [
  { group: 'replied', label: 'Replied' },
  { group: 'review', label: 'Drafts to review' },
  { group: 'approved', label: 'Approved' },
  { group: 'sending', label: 'Sending' },
  { group: 'checking', label: 'Checking whether it went out' },
  { group: 'sent', label: 'Sent' },
  { group: 'paused', label: 'Paused' },
  { group: 'closed', label: 'Closed' },
];

const ROW_PX = 75;

/** The badge on a row: the stored state in one word, and for a draft its worst check. */
// eslint-disable-next-line react-refresh/only-export-components
export function rowStatus(item: OutboxItem): Status {
  if (item.touchState === 'replied' || item.touchState === 'bounced') return touchStatus[item.touchState];
  if (item.state === 'skipped') return messageStatus.skipped;
  if (item.touchState === 'closed') return touchStatus.closed;
  if (item.group === 'paused' && (item.state === 'drafted' || item.state === 'approved')) {
    return { label: 'Paused', tone: 'idle', icon: 'pause' };
  }
  if (item.state !== 'drafted' && item.state !== 'planned') return messageStatus[item.state];
  if (item.blockCount > 0) return { label: 'Blocked', tone: 'bad' };
  if (item.warnCount > 0) return { label: item.warnCount === 1 ? '1 warning' : `${item.warnCount} warnings`, tone: 'warn' };
  if (item.seq > 0) return { label: `Follow-up ${item.seq} of ${FOLLOWUP_COUNT}`, tone: 'idle' };
  return messageStatus.drafted;
}

/** The right of the first line: when an approved email is expected to send ("about 11:05 ET"), else the row's time or day. */
function when(item: OutboxItem, asOf: IsoTime): string {
  if (item.state === 'approved' && item.schedule) return item.schedule.projectedClock ?? item.schedule.text.replace(/^Sends (later, )?/, '');
  return ageDays(item.at, asOf) === 0 ? formatLocalTime(item.at) : formatDay(item.at).replace(/^\S+ /, '');
}

type DayPart = { key: string; label: string; rows: OutboxItem[] };

/**
 * The Approved rows split by the New York day the sender expects to send them, in day order. With thousands approved
 * only the first days have times; the rows after them share one part. A row the sender will not send as it stands (a
 * paused company, no address) has no day and goes last, in its own part.
 */
function dayParts(rows: OutboxItem[], asOf: IsoTime): DayPart[] {
  const byDay = new Map<string, OutboxItem[]>();
  const later: OutboxItem[] = [];
  const unscheduled: OutboxItem[] = [];
  for (const r of rows) {
    const day = r.schedule?.projectedDay;
    if (day) {
      const list = byDay.get(day);
      if (list) list.push(r);
      else byDay.set(day, [r]);
    } else if (r.schedule?.laterThan) later.push(r);
    else unscheduled.push(r);
  }
  const parts = [...byDay.entries()]
    .sort(([a], [b]) => (a < b ? -1 : 1))
    .map(([day, list]) => ({ key: day, label: formatSendDay(day, asOf), rows: list }));
  const after = later[0]?.schedule?.laterThan;
  if (after) parts.push({ key: 'later', label: `Later, after ${formatDueDay(after)}`, rows: later });
  if (unscheduled.length > 0) parts.push({ key: 'unscheduled', label: 'Not scheduled', rows: unscheduled });
  return parts;
}

type Extra = { asOf: IsoTime; counts: OutboxCounts; closedBreakdown: OutboxView['closedBreakdown']; sentToday: number };

/** The muted note at the right of a group head. */
function groupNote(group: OutboxGroup, rows: OutboxItem[], x: Extra): string | null {
  switch (group) {
    case 'replied':
      return 'holds the company';
    case 'approved': {
      if (rows.some((i) => i.schedule?.laterThan)) return null; // the days after the last one with times are not counted
      const days = new Set(rows.map((i) => i.schedule?.projectedDay).filter(Boolean)).size;
      return days > 1 ? `over ${days} days` : null;
    }
    case 'sent':
      return `${x.sentToday} today`;
    case 'paused': {
      const names = [...new Set(rows.map((i) => i.company.name))];
      return names.length > 0 ? `${names.join(', ')}, by you` : null;
    }
    case 'closed': {
      const b = x.closedBreakdown;
      return `bounced ${b.bounced}, skipped ${b.skipped}, company closed ${b.companyClosed}, no-go ${b.noGo}`;
    }
    default:
      return null;
  }
}

/**
 * The group a selected row shows in. A refresh can move it (approved, sent); while it stays selected it
 * keeps the group it had when it was selected, so nothing moves under the cursor (spec section 6).
 */
function useHeldSlot(items: OutboxItem[], selected: Id | null): (i: OutboxItem) => Slot {
  const [held, setHeld] = useState<{ id: Id; group: Slot } | null>(null);
  const current = selected === null ? undefined : items.find((i) => i.touchId === selected);
  let next = held;
  if (!current) next = null;
  else if (held?.id !== current.touchId) next = { id: current.touchId, group: slotOf(current) };
  // Adjusting state while rendering: React re-runs this render at once and the second pass changes nothing.
  if (next !== held) setHeld(next);
  return (i) => (next !== null && i.touchId === next.id ? next.group : slotOf(i));
}

function Row({
  item,
  asOf,
  active,
  onSelect,
  rowRef,
  fix,
}: {
  fix?: boolean;
  item: OutboxItem;
  asOf: IsoTime;
  active: boolean;
  onSelect: (id: Id) => void;
  rowRef: Ref<HTMLDivElement>;
}) {
  const replied = item.touchState === 'replied';
  return (
    <div
      role="option"
      aria-selected={active}
      data-active={active}
      data-touch={item.touchId}
      tabIndex={-1}
      ref={rowRef}
      onClick={() => onSelect(item.touchId)}
      className={cn(
        'grid cursor-default gap-[3px] border-b py-2.5 pr-3 pl-3.5 outline-none hover:bg-muted/55',
        active && 'bg-muted shadow-[inset_2px_0_0_var(--foreground)] hover:bg-muted',
        replied && (active ? 'shadow-[inset_3px_0_0_var(--ok-dot)]' : 'shadow-[inset_2px_0_0_var(--ok-dot)]'),
      )}
    >
      <div className="flex min-w-0 items-baseline gap-1.5">
        <b className="font-medium whitespace-nowrap">{item.person.name}</b>
        <span className="truncate text-[13px] text-muted-foreground">{item.company.name}</span>
        <span className="ml-auto text-xs whitespace-nowrap text-muted-foreground tabular-nums">{when(item, asOf)}</span>
      </div>
      <div className="truncate text-[13px] text-muted-foreground">{item.preview}</div>
      <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
        <StatusBadge status={rowStatus(item)} dot />
        <span className="truncate">{item.summary}</span>
        {item.h1b || fix ? (
          <span className="ml-auto flex flex-none items-center gap-2">
            {item.h1b ? <Badge variant="idle" title={item.h1b.detail}>{item.h1b.label}</Badge> : null}
            {fix ? (
              // The row opens the email, and its Blocking card there carries the button that fixes it.
              <span aria-hidden className="flex items-center gap-1 font-medium text-foreground">
                Fix
                <ArrowRight className="size-3" />
              </span>
            ) : null}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function ImportedReplies() {
  const client = usePageClient('outbox');
  const cache = useQueryClient();
  const queryKey = ['imported-replies', client.source];
  const list = useQuery({ queryKey, queryFn: () => client.importedReplies() });
  const sort = useMutation({
    mutationFn: ({ id, revision, kind }: { id: number; revision: number; kind: Exclude<ReplyKind, 'unsorted'> }) =>
      client.sortImport(id, kind, revision, { requestId: newRequestId() }),
    onSuccess: () => cache.invalidateQueries(),
  });
  if (list.isError) return <p role="alert">Could not load imported replies.</p>;
  if (!list.data?.length) return null;
  return (
    <details className="max-h-60 overflow-auto border-b p-3 text-sm">
      <summary className="cursor-pointer">Imported replies without email ({list.data.length})</summary>
      {list.data.map((row) => (
        <form key={row.touchId} className="my-2 flex flex-wrap items-center gap-2" onSubmit={(event) => {
          event.preventDefault();
          const kind = new FormData(event.currentTarget).get('kind');
          if (kind === 'interested' || kind === 'not_now' || kind === 'said_no' || kind === 'asked_to_stop')
            sort.mutate({ id: row.touchId, revision: row.revision, kind });
        }}>
          <label>{row.company}, {row.contact}, {row.repliedAt.slice(0, 10)}
            <select name="kind" required defaultValue="" className="ml-2 bg-background">
              <option value="">Choose outcome</option>
              <option value="interested">Interested</option>
              <option value="not_now">Not now</option>
              <option value="said_no">Said no (stop contact)</option>
              <option value="asked_to_stop">Asked to stop (stop contact)</option>
            </select>
          </label>
          <Button type="submit" size="sm" disabled={sort.isPending}>Save outcome</Button>
        </form>
      ))}
      {sort.isError && <p role="alert">{sort.error.message}</p>}
    </details>
  );
}

export function OutboxList({
  items,
  selected,
  onSelect,
  advanceRef,
  ...extra
}: {
  items: OutboxItem[];
  selected: Id | null;
  onSelect: (touchId: Id) => void;
  /** Filled with the function that moves the selection on from a row he just acted on. */
  advanceRef: MutableRefObject<((from: Id) => void) | null>;
} & Extra) {
  const say = useAnnounce();
  const edits = useEdits();
  useEditsVersion(); // re-render when unsaved text appears or goes, so the Approve count stays true
  const approveBatch = useApproveBatch();
  const approving = useApproveRun();
  const [batch, setBatch] = useState<OutboxItem[] | null>(null);
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState<ReadonlySet<OutboxGroup>>(() => new Set(['closed']));
  // Rows he has seen. A refetch that brings new ones holds them behind an "N new" pill until he asks.
  const [seen, setSeen] = useState<ReadonlySet<Id>>(() => new Set(items.map((i) => i.touchId)));
  const [scroller, setScroller] = useState<HTMLElement | null>(null);
  const scrollers = useRef<RowScrollers>(new Map());
  const rowEls = useRef(new Map<Id, HTMLElement>());
  /** A row he moved to that is not on screen yet: it takes the focus when it renders. */
  const wanted = useRef<Id | null>(null);

  // Blocked drafts sort after every other row, so inside Drafts to review they follow the ones he can approve.
  const ranked = [...items].sort((a, b) => Number(isBlocked(a)) - Number(isBlocked(b)) || byKey(a, b));
  const ordered = useStableOrder(ranked, selected, (i) => i.touchId, slotOf);
  const slot = useHeldSlot(items, selected);
  const isFresh = (i: OutboxItem) => !seen.has(i.touchId) && i.touchId !== selected;
  const q = query.trim().toLowerCase();
  const matches = (i: OutboxItem) => q === '' || [i.person.name, i.company.name, i.subject].some((s) => s.toLowerCase().includes(q));

  const hasUnsaved = (messageId: Id) => edits.get(messageId) !== undefined;
  const approvable = approvableDrafts(items, hasUnsaved);
  const cleanCount = cleanDrafts(items, hasUnsaved).length;
  const split = splitText(cleanCount, approvable.length - cleanCount);
  const stays = heldBackText(heldBack(items, hasUnsaved));
  // One batch at a time: while one waits or runs the bar is away.
  const canReview = approvable.length > 0 && !approving.busy;
  // The dialog gets the drafts as they are the moment he asks, so what he reads is what he approves.
  const openBatch = () => {
    const now = approvableDrafts(items, hasUnsaved);
    if (now.length > 0) setBatch(now);
  };

  const buckets = GROUPS.map(({ group, label }) => {
    const all = ordered.filter((i) => (slot(i) === 'blocked' ? 'review' : slot(i)) === group && matches(i));
    const fresh = all.filter(isFresh);
    // Approved rows read in day order, with the ones that have no day last, so j and k follow what is on screen.
    const shown = (group === 'approved' ? dayParts(all.filter((i) => !isFresh(i)), extra.asOf).flatMap((p) => p.rows) : all.filter((i) => !isFresh(i)));
    // Ready first, blocked after, each in list order. A selected row keeps its held slot, so it does not jump between them.
    const ready = shown.filter((i) => slot(i) !== 'blocked');
    const blocked = shown.filter((i) => slot(i) === 'blocked');
    return { group, label, ready, blocked, rows: [...ready, ...blocked], fresh: fresh.length };
  });
  const open = (group: OutboxGroup) => !collapsed.has(group);
  const visible = buckets.flatMap((b) => (open(b.group) ? b.rows : []));
  const anyFresh = buckets.some((b) => b.fresh > 0);

  const reveal = () => setSeen(new Set(items.map((i) => i.touchId)));

  // The selection lives in the URL, which renders late: j and k step from the row he moved to last.
  const live = useLiveSelection<Id>();

  /** Scrolls a row into view. A long list renders only what is on screen, so a row far away is found by its place. */
  const show = (id: Id) => {
    const el = rowEls.current.get(id);
    if (el) el.scrollIntoView?.({ block: 'nearest' });
    else for (const scrollTo of scrollers.current.values()) if (scrollTo(id)) return;
  };

  const go = (id: Id) => {
    live.move(id);
    wanted.current = null;
    onSelect(id);
    const item = items.find((i) => i.touchId === id);
    if (item) say(`${item.person.name}, ${item.company.name}, ${rowStatus(item).label.toLowerCase()}`);
    show(id);
    // Selection and focus move together (spec section 12), so a screen reader follows the row.
    const el = rowEls.current.get(id);
    if (el) el.focus({ preventScroll: true });
    else wanted.current = id;
  };

  const move = (step: 1 | -1) => {
    const order = visible.map((i) => i.touchId);
    if (order.length === 0) return;
    const from = live.latest();
    const at = from === null ? -1 : order.indexOf(from);
    const id = at === -1 ? order[0] : order[Math.min(Math.max(at + step, 0), order.length - 1)];
    if (id !== undefined && id !== from) go(id);
  };

  // After approve, skip or withdraw, the selection moves on: the next row in the same group, else the one before it.
  // The acted row then settles in its new group. Nothing else in the group means it stays where it is.
  const advance = (from: Id) => {
    const bucket = buckets.find((b) => b.rows.some((i) => i.touchId === from));
    if (!bucket || !open(bucket.group)) return;
    const at = bucket.rows.findIndex((i) => i.touchId === from);
    const target = bucket.rows[at + 1] ?? bucket.rows[at - 1];
    if (target) go(target.touchId);
  };
  useEffect(() => {
    advanceRef.current = advance;
    return () => {
      advanceRef.current = null;
    };
  });
  // A row opened by the page (on arrival) scrolls into view; one already in view does not move.
  useEffect(() => {
    if (selected !== null && scroller) show(selected);
  }, [selected, scroller]);

  const moveGroup = (step: 1 | -1) => {
    if (step === 1 && anyFresh) {
      reveal();
      return;
    }
    const groups = buckets.filter((b) => open(b.group) && b.rows.length > 0);
    if (groups.length === 0) return;
    const from = live.latest();
    const at = from === null ? -1 : groups.findIndex((b) => b.rows.some((i) => i.touchId === from));
    const target = groups[Math.min(Math.max(at + step, 0), groups.length - 1)];
    const id = target?.rows[0]?.touchId;
    if (id !== undefined && id !== from) go(id);
  };

  useHotkeys([
    { keys: 'j', label: 'Next row', group: 'Everywhere', run: () => move(1) },
    { keys: 'arrowdown', label: 'Next row', group: 'Everywhere', run: () => move(1) },
    { keys: 'k', label: 'Previous row', group: 'Everywhere', run: () => move(-1) },
    { keys: 'arrowup', label: 'Previous row', group: 'Everywhere', run: () => move(-1) },
    { keys: 'shift+j', label: 'Next group (shows new rows first)', group: 'Outbox', run: () => moveGroup(1) },
    { keys: 'shift+k', label: 'Previous group', group: 'Outbox', run: () => moveGroup(-1) },
    { keys: 'shift+a', label: 'Review and approve the clean drafts', group: 'Outbox', enabled: canReview, run: openBatch },
  ]);

  const toggle = (group: OutboxGroup) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(group)) next.delete(group);
      else next.add(group);
      return next;
    });

  const rowRef = (id: Id) => (el: HTMLDivElement | null) => {
    if (!el) {
      rowEls.current.delete(id);
      return;
    }
    rowEls.current.set(id, el);
    if (wanted.current !== id) return;
    wanted.current = null;
    el.focus({ preventScroll: true });
  };

  const row = (item: OutboxItem) => (
    <Row
      key={item.touchId}
      item={item}
      asOf={extra.asOf}
      active={item.touchId === selected}
      onSelect={go}
      rowRef={rowRef(item.touchId)}
      fix={slot(item) === 'blocked'}
    />
  );
  const rows = (name: string, list: OutboxItem[]) => (
    <VirtualRows name={name} items={list} keyOf={(i) => i.touchId} estimate={ROW_PX} scroller={scroller} scrollers={scrollers} render={row} />
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-none items-center gap-2 border-b px-3 py-2.5">
        <div className="relative flex-1">
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter by person, company or subject"
            aria-label="Filter"
            className="pl-8"
          />
        </div>
      </div>
      {approving.run ? <ApproveRunStrip key={approving.run.id} run={approving.run} onStop={approving.stop} onDismiss={approving.dismiss} onOpen={go} /> : null}
      <ImportedReplies />
      <div ref={setScroller} className="relative min-h-0 flex-1 overflow-y-auto">
        <div>
        {items.length === 0 ? (
          <EmptyState icon={Inbox} title="No drafts to review.">
            Paste people for a picked company in the side terminal. Claude&apos;s drafts show up here.
          </EmptyState>
        ) : (
          buckets.map((b) => {
            const count = extra.counts[b.group];
            if (count === 0 && b.rows.length === 0 && b.fresh === 0) return null;
            const note = groupNote(b.group, b.rows, extra);
            const isOpen = open(b.group);
            return (
              <section key={b.group} data-group={b.group} aria-label={b.label}>
                <button
                  type="button"
                  data-group-head={b.group}
                  aria-expanded={isOpen}
                  onClick={() => toggle(b.group)}
                  className="flex h-8 w-full items-center gap-1.5 border-b bg-subtle px-3 text-left text-xs font-medium text-muted-foreground outline-none focus-visible:ring-[3px] focus-visible:ring-ring/70"
                >
                  <ChevronDown aria-hidden className={cn('size-3.5 transition-transform', !isOpen && '-rotate-90')} />
                  {b.group === 'replied' ? <Reply aria-hidden className="size-3.5 text-ok" /> : null}
                  <span data-label>{b.label}</span>
                  <span className="tabular-nums">{formatCount(count)}</span>
                  {note ? <span className="ml-auto truncate font-normal">{note}</span> : null}
                </button>
                {isOpen && b.fresh > 0 ? (
                  <div className="flex justify-center border-b py-1.5">
                    <button
                      type="button"
                      onClick={reveal}
                      className="rounded-full border border-info-bd bg-info-bg px-2.5 py-0.5 text-xs font-medium text-info outline-none focus-visible:ring-[3px] focus-visible:ring-ring/70"
                    >
                      {`${formatCount(b.fresh)} new`}
                    </button>
                  </div>
                ) : null}
                {isOpen && b.group === 'review' && canReview ? (
                  <div role="group" aria-label="Approve clean drafts" className="grid gap-1 border-b bg-subtle/60 px-3 py-1.5">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-medium text-muted-foreground tabular-nums">{`${formatCount(approvable.length)} ready to approve`}</span>
                      <Button type="button" variant="outline" size="sm" className="ml-auto" onClick={openBatch}>
                        {`Review ${formatCount(approvable.length)}`}
                        <Kbd aria-hidden>⇧A</Kbd>
                      </Button>
                    </div>
                    {split || stays ? (
                      <p className="text-xs text-muted-foreground">
                        {split ? <span>{split}</span> : null}
                        {split && stays ? ' ' : null}
                        {stays ? <span>{stays}</span> : null}
                      </p>
                    ) : null}
                  </div>
                ) : null}
                {isOpen && (b.group !== 'review' || b.ready.length > 0 || b.blocked.length === 0) ? (
                  <div role="listbox" aria-label={b.label}>
                    {b.group === 'approved' ? (
                      dayParts(b.rows, extra.asOf).map((part) => (
                        <div key={part.key} data-day-part={part.key}>
                          <div className="flex h-7 items-center gap-1.5 border-b bg-subtle/60 px-3 text-xs font-medium text-muted-foreground">
                            <span data-label>{part.label}</span>
                            <span className="tabular-nums">{formatCount(part.rows.length)}</span>
                          </div>
                          {rows(`approved:${part.key}`, part.rows)}
                        </div>
                      ))
                    ) : (
                      rows(b.group, b.group === 'review' ? b.ready : b.rows)
                    )}
                  </div>
                ) : null}
                {isOpen && b.group === 'review' && b.blocked.length > 0 ? (
                  <>
                    <div
                      data-subgroup="blocked"
                      className="flex h-7 items-center gap-1.5 border-b bg-subtle/60 px-3 text-xs font-medium text-muted-foreground"
                    >
                      <OctagonAlert aria-hidden className="size-3.5" />
                      {`Blocked, fix first (${formatCount(b.blocked.length)})`}
                    </div>
                    <div role="listbox" aria-label="Blocked, fix first">
                      {rows('blocked', b.blocked)}
                    </div>
                  </>
                ) : null}
              </section>
            );
          })
        )}
        </div>
      </div>
      <ApproveBatchDialog
        drafts={batch}
        onClose={() => setBatch(null)}
        onConfirm={(picked) => {
          approveBatch(picked);
          setBatch(null);
        }}
      />
    </div>
  );
}

/** Loading: list rows as blocks at their real height. */
export function OutboxListSkeleton() {
  return (
    <div aria-hidden>
      {Array.from({ length: 8 }, (_, i) => (
        <div key={i} className="grid gap-2 border-b py-2.5 pr-3 pl-3.5" style={{ height: ROW_PX }}>
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-3 w-56" />
          <Skeleton className="h-3 w-32" />
        </div>
      ))}
    </div>
  );
}
