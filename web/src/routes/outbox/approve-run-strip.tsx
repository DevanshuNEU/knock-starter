import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { ApproveRefusal, ApproveRun, Id } from '@/api';
import { VirtualRows } from '@/components/virtual-rows';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { notApprovedText, runText } from './approve-batch';

function Refused({ rows, onOpen }: { rows: ApproveRefusal[]; onOpen: (touchId: Id) => void }) {
  const [open, setOpen] = useState(false);
  const [scroller, setScroller] = useState<HTMLElement | null>(null);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="-ml-1 flex items-center gap-1 rounded px-1 text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/70"
      >
        <ChevronDown aria-hidden className={cn('size-3.5 transition-transform', !open && '-rotate-90')} />
        {notApprovedText(rows.length)}
      </button>
      {open ? (
        <div ref={setScroller} className="mt-1 max-h-60 overflow-y-auto border-t">
          <div>
            <VirtualRows
              name="refused"
              items={rows}
              keyOf={(r) => r.messageId}
              estimate={56}
              scroller={scroller}
              render={(r) => (
                <button
                  key={r.messageId}
                  type="button"
                  disabled={r.touchId === null}
                  onClick={() => (r.touchId === null ? undefined : onOpen(r.touchId))}
                  className="grid w-full gap-0.5 border-b py-2 text-left text-[13px] outline-none hover:bg-muted/55 focus-visible:bg-muted"
                >
                  <span className="flex min-w-0 items-baseline gap-1.5">
                    <span className="font-medium whitespace-nowrap">{r.personName || 'A deleted draft'}</span>
                    <span className="truncate text-muted-foreground">{r.companyName}</span>
                  </span>
                  <span className="text-xs text-muted-foreground">{r.reason}</span>
                </button>
              )}
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * How the approve all run stands, at the top of the list: the store's own count while it works, then what was approved
 * and what was not, with the reason. It stays until he dismisses it, so he can leave and come back to it.
 */
export function ApproveRunStrip({
  run,
  onStop,
  onDismiss,
  onOpen,
}: {
  run: ApproveRun;
  onStop: () => void;
  onDismiss: () => void;
  onOpen: (touchId: Id) => void;
}) {
  const [stopping, setStopping] = useState(false);
  const running = run.state === 'running';
  return (
    <section aria-label="Approve all" className="grid flex-none gap-2 border-b bg-subtle/60 px-3 py-2.5">
      <div className="flex items-start gap-3">
        <p className="flex-1 self-center text-sm font-medium tabular-nums">{runText(run)}</p>
        {running ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={stopping}
            onClick={() => {
              setStopping(true);
              onStop();
            }}
          >
            {stopping ? 'Stopping' : 'Stop'}
          </Button>
        ) : (
          <Button type="button" variant="ghost" size="sm" onClick={onDismiss}>
            Dismiss
          </Button>
        )}
      </div>
      {running ? (
        <>
          <div
            role="progressbar"
            aria-label="Approving drafts"
            aria-valuemin={0}
            aria-valuemax={run.total}
            aria-valuenow={run.done}
            className="h-1 overflow-hidden rounded-full bg-border"
          >
            <div className="h-full bg-foreground transition-[width] duration-200 ease-out motion-reduce:transition-none" style={{ width: `${(100 * run.done) / run.total}%` }} />
          </div>
          <p className="text-xs text-muted-foreground">You can close this page.</p>
        </>
      ) : null}
      {run.refused.length > 0 ? <Refused rows={run.refused} onOpen={onOpen} /> : null}
    </section>
  );
}
