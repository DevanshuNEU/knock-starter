import { useState } from 'react';
import type { Id, OutboxItem } from '@/api';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { VirtualRows } from '@/components/virtual-rows';
import { formatCount } from '@/lib/format';
import { FOLLOWUP_COUNT } from '@/lib/followups';
import { approveTitle, batchSummary } from './approve-batch';

const kindOf = (d: OutboxItem) => (d.seq === 0 ? 'First email' : `Follow-up ${d.seq} of ${FOLLOWUP_COUNT}`);

function SectionHead({ children }: { children: string }) {
  return <div className="sticky top-0 z-10 border-b bg-subtle px-1 py-1 text-xs font-medium text-muted-foreground">{children}</div>;
}

function DraftRow({ d, on, toggle }: { d: OutboxItem; on: boolean; toggle: (id: Id) => void }) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5 border-b py-2.5 text-sm hover:bg-muted/55">
      <Checkbox className="mt-0.5" checked={on} onCheckedChange={() => toggle(d.messageId)} />
      <span className="grid min-w-0 flex-1 gap-0.5">
        <span className="flex items-baseline gap-1.5">
          <span className="font-medium whitespace-nowrap">{d.person.name}</span>
          <span className="truncate text-[13px] text-muted-foreground">{d.company.name}</span>
          <span className="ml-auto text-xs whitespace-nowrap text-muted-foreground">{kindOf(d)}</span>
        </span>
        <span className="truncate text-[13px] text-muted-foreground">{d.subject}</span>
        {d.warnCount > 0 ? (
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span aria-hidden className="size-1.5 flex-none rounded-full bg-warn-dot" />
            <span className="truncate">{d.summary}</span>
          </span>
        ) : null}
      </span>
    </label>
  );
}

function Body({ drafts, onClose, onConfirm }: { drafts: OutboxItem[]; onClose: () => void; onConfirm: (picked: OutboxItem[]) => void }) {
  // Clean drafts start ticked. A draft with a warning is his call, so it starts unticked.
  const [ticked, setTicked] = useState<ReadonlySet<Id>>(() => new Set(drafts.filter((d) => d.warnCount === 0).map((d) => d.messageId)));
  const [scroller, setScroller] = useState<HTMLElement | null>(null);
  const picked = drafts.filter((d) => ticked.has(d.messageId));
  const all = picked.length === drafts.length;
  const clean = drafts.filter((d) => d.warnCount === 0);
  const warned = drafts.filter((d) => d.warnCount > 0);
  const toggle = (id: Id) =>
    setTicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const row = (d: OutboxItem) => <DraftRow key={d.messageId} d={d} on={ticked.has(d.messageId)} toggle={toggle} />;

  return (
    <DialogContent showCloseButton={false} className="sm:max-w-xl">
      <DialogHeader>
        <DialogTitle>{approveTitle(picked.length)}</DialogTitle>
        <DialogDescription>{picked.length > 0 ? batchSummary(picked) : 'Tick the drafts to approve.'}</DialogDescription>
      </DialogHeader>
      <div>
        <label className="flex items-center gap-2.5 border-b pb-2 text-sm font-medium">
          <Checkbox
            aria-label="Select all"
            checked={all}
            onCheckedChange={() => setTicked(all ? new Set() : new Set(drafts.map((d) => d.messageId)))}
          />
          <span aria-hidden>Select all</span>
          <span className="ml-auto text-xs font-normal text-muted-foreground tabular-nums">{`${formatCount(picked.length)} of ${formatCount(drafts.length)}`}</span>
        </label>
        <div ref={setScroller} className="max-h-[60vh] overflow-y-auto">
          <div>
            {clean.length > 0 && warned.length > 0 ? <SectionHead>{`No warnings (${formatCount(clean.length)})`}</SectionHead> : null}
            <VirtualRows name="clean" items={clean} keyOf={(d) => d.messageId} estimate={62} scroller={scroller} render={row} />
            {warned.length > 0 ? <SectionHead>{`With warnings (${formatCount(warned.length)})`}</SectionHead> : null}
            <VirtualRows name="warned" items={warned} keyOf={(d) => d.messageId} estimate={80} scroller={scroller} render={row} />
          </div>
        </div>
      </div>
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="button" disabled={picked.length === 0} onClick={() => onConfirm(picked)}>
          {picked.length === 0 ? 'Approve' : `Approve ${formatCount(picked.length)}`}
        </Button>
      </DialogFooter>
    </DialogContent>
  );
}

/**
 * The list of drafts the Approve bar opens: clean ones first and ticked, then drafts with warnings, unticked. It is
 * open while `drafts` is set. It never approves anything itself: its confirm hands the ticked drafts to the caller,
 * which queues the undoable batch.
 */
export function ApproveBatchDialog({
  drafts,
  onClose,
  onConfirm,
}: {
  drafts: OutboxItem[] | null;
  onClose: () => void;
  onConfirm: (picked: OutboxItem[]) => void;
}) {
  return (
    <Dialog open={drafts !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      {drafts ? <Body drafts={drafts} onClose={onClose} onConfirm={onConfirm} /> : null}
    </Dialog>
  );
}
