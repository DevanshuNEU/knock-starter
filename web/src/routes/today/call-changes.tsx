import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { useTodaySource, type CallAction, type CallChangeRow } from './source';

/**
 * Calls Knock holds that his mail says were cancelled or moved (Dec 22). Each waits for his click: Keep clears the date
 * (a cancel, or a move with no new time) or moves it, everywhere Knock holds it; Not right leaves the call as it was.
 * Same row rhythm as a new call; its first Keep is the card's black button only when no new call comes first.
 */
export function CallChanges({ changes, lead = true }: { changes: CallChangeRow[] | null | undefined; lead?: boolean }) {
  if (!changes?.length) return null;
  return (
    <ul className="rows" aria-label="Calls cancelled or moved in your mail">
      {changes.map((c, i) => <Change key={c.changeId} c={c} first={lead && i === 0} />)}
    </ul>
  );
}

/** "Call cancelled: Acme, Tue Dec 22", "Call moved: Acme, Tue Dec 22 to Wed Dec 23 2pm". */
function changeLine(c: CallChangeRow): { lead: string; rest: string; keep: string; then: string } {
  if (c.kind === 'cancel') {
    return { lead: 'Call cancelled: ', rest: `, ${c.oldWhen}`, keep: 'Keep as cancelled', then: 'Keep as cancelled clears the date.' };
  }
  if (c.newWhen) {
    return { lead: 'Call moved: ', rest: `, ${c.oldWhen} to ${c.newWhen}`, keep: 'Keep new date', then: 'Keep new date moves it.' };
  }
  return { lead: 'Call moved: ', rest: `, ${c.oldWhen}, no new time yet`, keep: 'Keep as moved', then: 'Keep as moved clears the date until a new time comes.' };
}

function Change({ c, first }: { c: CallChangeRow; first: boolean }) {
  const source = useTodaySource();
  const cache = useQueryClient();
  const decide = useMutation({
    mutationFn: (action: CallAction) => {
      if (!source.decideCallChange) throw new Error('This view cannot save a choice.');
      return source.decideCallChange(c.changeId, action, c.revision);
    },
    onSuccess: () => cache.invalidateQueries(),
  });
  const busy = decide.isPending;
  const line = changeLine(c);
  return (
    <li className="newcall">
      <span className="dot" aria-hidden />
      <p className="what">
        {line.lead}
        <span className="co">{c.companyName}</span>
        {line.rest}
      </p>
      <p className="detail">{`${c.signalLabel}. ${line.then}`}</p>
      <div className="act">
        <Button size="sm" variant={first ? 'default' : 'outline'} className="tbtn" disabled={busy}
          aria-label={`${line.keep} for ${c.companyName}`} onClick={() => decide.mutate('keep')}>
          {busy && decide.variables === 'keep' ? 'Saving' : line.keep}
        </Button>
        <button type="button" className="tlink" disabled={busy} aria-label={`The change for ${c.companyName} is not right`}
          onClick={() => decide.mutate('dismiss')}>
          {busy && decide.variables === 'dismiss' ? 'Putting it away' : 'Not right'}
        </button>
      </div>
      {decide.isError ? (
        <p role="alert" className="detail err">{`Knock could not save that: ${decide.error.message} Reload Today and choose again.`}</p>
      ) : null}
    </li>
  );
}
