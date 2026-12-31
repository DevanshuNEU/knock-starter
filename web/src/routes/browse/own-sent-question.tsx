import { useId, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { queryKeys, usePageClient, type OwnSentGroup } from '@/api';
import { Button } from '@/components/ui/button';
import { usePendingWrite } from '@/pending/pending';

/**
 * Sent outside Knock (#354): people he emailed by hand that Knock could still cold-email. Jobs asks one question, with
 * the people in groups (a company, or a domain when Knock has none). Add makes them known to Knock, so it never
 * cold-emails them; Dismiss puts the group away for good. Groups that are probably not job contacts are folded away
 * but stay his to answer. Nothing here writes until he clicks.
 */

const SHOWN = 6;
const CHIP = 'h-8 px-3 text-xs max-sm:h-11 max-sm:min-w-11';

export function OwnSentQuestion() {
  const client = usePageClient('plan');
  const query = useQuery({ queryKey: queryKeys.ownSent, queryFn: () => client.ownSent() });
  const [all, setAll] = useState(false);
  const titleId = useId();
  const answer = useOwnSentAnswer();
  const view = query.data;
  if (!view || !view.text) return null;
  const shown = all ? view.groups : view.groups.slice(0, SHOWN);
  const hidden = view.groups.length - shown.length;
  return (
    <section aria-label="Sent outside Knock" className="grid max-w-3xl gap-2">
      <div role="group" aria-labelledby={titleId} className="grid gap-3 rounded-md border bg-card px-4 py-3 text-sm">
        <p id={titleId} className="font-medium">{view.text}</p>
        {shown.length > 0 && (
          <ul className="grid gap-3">
            {shown.map((g) => <GroupRow key={g.key} g={g} answer={answer} />)}
          </ul>
        )}
        {hidden > 0 && (
          <Button type="button" size="sm" variant="ghost" className={`${CHIP} justify-self-start`} onClick={() => setAll(true)}>
            {`Show ${hidden} more`}
          </Button>
        )}
        {view.other.length > 0 && (
          <details className="grid gap-2 border-t pt-3">
            <summary className="cursor-pointer text-muted-foreground max-sm:py-3">{`Probably not job contacts (${view.other.length})`}</summary>
            <ul className="mt-3 grid gap-3">
              {view.other.map((g) => <GroupRow key={g.key} g={g} answer={answer} />)}
            </ul>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className={`${CHIP} mt-3`}
              onClick={() => answer(view.other.map((g) => g.key), false, `own-sent:other`)}
            >
              {`Dismiss all ${view.other.length}`}
            </Button>
          </details>
        )}
      </div>
    </section>
  );
}

type Answer = (keys: string[], add: boolean, id: string) => void;

/** His answer, sent at once; the question is read again when it is in. */
function useOwnSentAnswer(): Answer {
  const client = usePageClient('plan');
  const queryClient = useQueryClient();
  const write = usePendingWrite();
  return (keys, add, id) =>
    write({
      id,
      label: add ? 'Added' : 'Dismissed',
      afterCommit: add ? 'Added' : 'Dismissed',
      patches: [],
      immediate: true,
      commit: (o) => client.answerOwnSent(keys, add, o).then(() => queryClient.invalidateQueries({ queryKey: queryKeys.ownSent })),
    });
}

function GroupRow({ g, answer }: { g: OwnSentGroup; answer: Answer }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div className="grid min-w-0 gap-0.5">
        <p className="flex flex-wrap gap-x-2">
          <span className="font-medium">{g.name}</span>
          <span className="text-muted-foreground">{g.detail}</span>
        </p>
        <p className="break-all text-xs text-muted-foreground">{g.addresses.join(', ')}</p>
        {!g.canAdd && <p className="text-xs text-muted-foreground">No company to add them to.</p>}
      </div>
      <div className="flex gap-2">
        {g.canAdd && (
          <Button type="button" size="sm" className={CHIP} aria-label={`Add ${g.name}`} onClick={() => answer([g.key], true, `own-sent:${g.key}`)}>
            Add
          </Button>
        )}
        <Button type="button" size="sm" variant="outline" className={CHIP} aria-label={`Dismiss ${g.name}`} onClick={() => answer([g.key], false, `own-sent:${g.key}`)}>
          Dismiss
        </Button>
      </div>
    </li>
  );
}
