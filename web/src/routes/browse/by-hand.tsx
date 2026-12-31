import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import { queryKeys, usePageClient, type ByHandCompany } from '@/api';
import { safeHref } from '@/lib/safe-href';
import { formatMonthDay } from '@/lib/short-dates';
import { cn } from '@/lib/utils';

/**
 * Check by hand (2026-12-21, his rule: nothing is missed, late is fine): the big companies Knock cannot read politely
 * right now, each with its careers page, why Knock is not reading it, and when a posting of it last came through. One
 * line on Jobs, closed at first; open, a short list that scrolls on its own. Nothing here writes. A company leaves the
 * list by itself once a board of it reads well again.
 */

const LINK =
  'rounded-sm underline decoration-foreground/30 underline-offset-3 outline-none hover:decoration-foreground focus-visible:ring-[3px] focus-visible:ring-ring/70';

export function CheckByHand() {
  const client = usePageClient('plan');
  const [open, setOpen] = useState(false);
  const query = useQuery({ queryKey: queryKeys.jobsByHand, queryFn: () => client.jobsByHand() });
  const companies = query.data?.companies;
  // Nothing to check by hand, or not read yet: no line at all. A failed read says so only once he opens it.
  if (!query.isError && (companies === undefined || companies.length === 0)) return null;
  const n = companies?.length;
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <section aria-label="Check by hand" className="grid gap-2 text-[13px]">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="by-hand-list"
        onClick={() => setOpen((v) => !v)}
        className={cn(LINK, 'inline-flex w-fit items-center gap-1 text-muted-foreground no-underline hover:text-foreground max-sm:min-h-11')}
      >
        <Chevron aria-hidden className="size-3.5" />
        {n === undefined
          ? 'Check by hand'
          : `Check by hand: ${n.toLocaleString('en-US')} big ${n === 1 ? 'company' : 'companies'} Knock cannot read right now`}
      </button>
      {open ? (
        query.isError ? (
          <p role="alert" id="by-hand-list">
            The list did not load. Nothing was changed.{' '}
            <button type="button" className="underline underline-offset-3" onClick={() => void query.refetch()}>
              Try again
            </button>
          </p>
        ) : (
          <ul id="by-hand-list" aria-label="Companies to check by hand" className="grid max-h-80 overflow-auto rounded-md border">
            {(companies ?? []).map((c) => (
              <Row key={c.companyId} company={c} />
            ))}
          </ul>
        )
      ) : null}
    </section>
  );
}

function Row({ company: c }: { company: ByHandCompany }) {
  const href = safeHref(c.careersUrl);
  return (
    <li data-by-hand={c.companyId} className="grid gap-x-6 gap-y-0.5 border-b px-4 py-2 last:border-b-0 sm:grid-cols-[minmax(0,1fr)_auto]">
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <span className="font-medium">{c.name}</span>
        <span className="text-muted-foreground">{c.why}</span>
      </p>
      <p className="flex flex-wrap items-baseline gap-x-4 text-xs text-muted-foreground">
        <span className="tabular-nums">{c.lastPostingAt ? `Last posting ${formatMonthDay(c.lastPostingAt)}` : 'No posting seen yet'}</span>
        {href ? (
          <a href={href} target="_blank" rel="noopener noreferrer" aria-label={`Open the ${c.name} careers page`} className={cn(LINK, 'inline-flex items-center gap-1 text-foreground')}>
            Open careers page
            <ExternalLink aria-hidden className="size-3" />
          </a>
        ) : (
          <span>No careers page on record</span>
        )}
      </p>
    </li>
  );
}
