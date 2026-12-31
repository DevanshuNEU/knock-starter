import { Reply } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { newRequestId, usePageClient } from '@/api';
import { formatLocalTime } from '@/lib/format';
import { ButtonLink, Card } from './parts';
import { importMonths, plural, shortDay, type TodayData } from './data';

/** Question 1: who replied and is waiting on him. Each row opens the reply in the Outbox. */
export function RepliesCard({ replies, imports }: Pick<TodayData, 'replies' | 'imports'>) {
  return (
    <Card area="reply" id="replies" icon={Reply} title="Replies waiting on you">
      {replies.length === 0 ? (
        <p className="why">No reply waits on you. A new reply shows here once Gmail has it.</p>
      ) : (
        <ul className="rows">
          {replies.map((r, i) => (
            <li key={r.touchId} className="reply">
              <span className="dot" aria-hidden />
              <div className="who">
                <span className="co">{r.company}</span>
                {r.role ? <span className="role">{r.role}</span> : null}
              </div>
              <time dateTime={r.at}>{`${shortDay(r.at)}, ${formatLocalTime(r.at)}`}</time>
              <p className="quote">{`“${r.quote}”`}</p>
              {r.holds > 0 ? <p className="holds">{`Holds ${plural(r.holds, 'approved email')} to ${r.company} until you answer or close it.`}</p> : null}
              <div className="act">
                <ButtonLink to={`/outbox/${r.touchId}`} primary={i === 0} aria-label={`Open reply from ${r.company}`}>
                  Open reply
                </ButtonLink>
              </div>
            </li>
          ))}
        </ul>
      )}
      {imports.length > 0 ? <OldImports imports={imports} /> : null}
    </Card>
  );
}

/** The replies that came in with the import and have no email in Knock: one line and his one click to clear them. */
function OldImports({ imports }: Pick<TodayData, 'imports'>) {
  const client = usePageClient('today');
  const cache = useQueryClient();
  const clear = useMutation({
    mutationFn: async () => {
      for (const row of imports) await client.sortImport(row.touchId, 'clear', row.revision, { requestId: newRequestId() });
    },
    onSettled: () => cache.invalidateQueries(),
  });
  const n = imports.length;
  return (
    <div className="on-text ruled bottom">
      <p className="endline">
        <span>{`${plural(n, 'reply', 'replies')} ${importMonths(imports)} came in before Knock kept email, so ${n === 1 ? 'it cannot' : 'none can'} open here.`}</span>
        <button type="button" className="tlink" disabled={clear.isPending} onClick={() => clear.mutate()}>
          {clear.isPending ? 'Clearing' : `Clear ${plural(n, 'old reply', 'old replies')}`}
        </button>
      </p>
      {clear.isError ? <p role="alert" className="endline"><span>Not every old reply was cleared. Reload Today and try again.</span></p> : null}
    </div>
  );
}
