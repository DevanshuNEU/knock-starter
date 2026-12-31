import { Link } from 'react-router';
import { FileText } from 'lucide-react';
import { ButtonLink, Card } from './parts';
import { plural, type TodayData } from './data';

/** Question 3: which drafts wait for his approval, as the Outbox checks them, and what holds approved emails back. */
export function DraftsCard({ drafts, holds, needsHoldEmail }: Pick<TodayData, 'drafts' | 'holds' | 'needsHoldEmail'>) {
  const { ready, pass, warn, blocked, total, first } = drafts;
  return (
    <Card area="draft" id="drafts" icon={FileText} title="Drafts waiting for you" note={total > 0 ? <span className="num">{`${ready} of ${total}`}</span> : null}>
      {total === 0 ? (
        <p className="why">No drafts to approve. New drafts arrive after the morning run.</p>
      ) : (
        <>
          <ul className="tally">
            <li><span className="num">{pass}</span><span>{pass === 1 ? 'passes every check' : 'pass every check'}</span></li>
            <li><span className="num">{warn}</span><span><span className="warnword">{warn === 1 ? 'has a warning' : 'have a warning'}</span> to read first</span></li>
            <li><span className="num">{blocked}</span><span><span className="badword">{blocked === 1 ? 'is blocked' : 'are blocked'}</span>{blocked === 1 ? ' and stays for you to fix' : ' and stay for you to fix'}</span></li>
          </ul>
          <div className="on-text">
            <ButtonLink to={first === null ? '/outbox' : `/outbox/${first}`} primary>
              {ready > 0 ? `Review ${plural(ready, 'draft')}` : 'Open the Outbox'}
            </ButtonLink>
          </div>
        </>
      )}
      {holds === null || holds.back.emails > 0 || holds.parked.emails > 0 || needsHoldEmail > 0 ? (
        <div className="on-text ruled bottom">
          {holds === null ? (
            <p className="endline" role="alert"><span>Knock could not read the held emails. Reload Today to try again.</span></p>
          ) : null}
          {holds !== null && holds.back.emails > 0 ? (
            <p className="endline">
              <span>
                {`${plural(holds.back.emails, 'approved email')} ${holds.back.emails === 1 ? 'is' : 'are'} held at ${plural(holds.back.companies, 'company', 'companies')} where someone wrote again.`}
              </span>
              <Link className="tlink" to="/outbox?holds=1">See holds</Link>
            </p>
          ) : null}
          {holds !== null && holds.parked.emails > 0 ? (
            <p className="endline">
              <span>{`Parked at ${plural(holds.parked.companies, 'company', 'companies')}, they come back if anyone there writes again.`}</span>
              <Link className="tlink" to="/outbox?holds=1">{`See ${plural(holds.parked.emails, 'parked email')}`}</Link>
            </p>
          ) : null}
          {needsHoldEmail > 0 ? (
            <p className="endline">
              <span>{`${plural(needsHoldEmail, 'item')} in Needs you ${needsHoldEmail === 1 ? 'holds' : 'hold'} up an email.`}</span>
              <Link className="tlink" to="/needs-you">Open Needs you</Link>
            </p>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
