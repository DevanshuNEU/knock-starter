import { useId, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { queryKeys, usePageClient, type InterviewQuestion } from '@/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { usePendingWrite } from '@/pending/pending';

/**
 * Interviewing (#349): a mock interview folder in the vault means he may be interviewing at a company Knock still emails.
 * Jobs asks one short question per company. Only his Yes closes it as Interviewing (the same close as his own, so every
 * email there stops); his No is remembered and the folder never asks again. After a Yes the same card asks the round and
 * the date of the next one, both skippable. Nothing here writes until he clicks.
 */

const ROUNDS = ['Recruiter call', 'Technical', 'Onsite', 'Final'] as const;
const ROUND_MAX = 80;
const CHIP = 'h-8 px-3 text-xs max-sm:h-11 max-sm:min-w-11';

export function InterviewQuestions() {
  const client = usePageClient('plan');
  const query = useQuery({ queryKey: queryKeys.interviews, queryFn: () => client.interviewQuestions() });
  const questions = query.data?.questions ?? [];
  if (questions.length === 0) return null;
  return (
    <section aria-label="Interviewing questions" className="grid max-w-3xl gap-2">
      {questions.map((q) => (q.step === 'details' ? <DetailsCard key={`${q.folder}:details`} q={q} /> : <AskCard key={q.folder} q={q} />))}
    </section>
  );
}

/** His answer, sent at once; the questions are read again when it is in. */
function useAnswer() {
  const client = usePageClient('plan');
  const queryClient = useQueryClient();
  const write = usePendingWrite();
  const reread = () => queryClient.invalidateQueries({ queryKey: queryKeys.interviews });
  return {
    answer: (folder: string, companyId: number | null) =>
      write({
        id: `interview:${folder}`,
        label: companyId === null ? 'Noted' : 'Closed as Interviewing',
        afterCommit: companyId === null ? 'Noted' : 'Closed as Interviewing',
        patches: [],
        immediate: true,
        commit: (o) => client.answerInterview(folder, companyId, o).then(reread),
      }),
    details: (folder: string, round: string, nextOn: string | null, skip: boolean) =>
      write({
        id: `interview-details:${folder}`,
        label: skip ? 'Skipped' : 'Details saved',
        afterCommit: skip ? 'Skipped' : 'Details saved',
        patches: [],
        immediate: true,
        commit: (o) => client.saveInterviewDetails(folder, { round, nextOn, skip }, o).then(reread),
      }),
  };
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id} className="grid gap-2 rounded-md border bg-card px-4 py-3 text-sm">
      <p id={id} className="font-medium">{title}</p>
      {children}
    </div>
  );
}

function AskCard({ q }: { q: InterviewQuestion }) {
  const { answer } = useAnswer();
  const one = q.step === 'interviewing' ? q.choices[0] : undefined;
  return (
    <Card title={q.text}>
      <p className="text-muted-foreground">
        {one ? `Yes closes ${one.name} and stops every email there.` : 'Pick the one you are interviewing at. It closes and every email there stops.'}
      </p>
      <div className="flex flex-wrap gap-2">
        {one ? (
          <>
            <Button type="button" size="sm" className={CHIP} onClick={() => answer(q.folder, one.companyId)}>Yes</Button>
            <Button type="button" size="sm" variant="outline" className={CHIP} onClick={() => answer(q.folder, null)}>No</Button>
          </>
        ) : (
          <>
            {q.choices.map((c) => (
              <Button key={c.companyId} type="button" size="sm" variant="outline" className={CHIP} onClick={() => answer(q.folder, c.companyId)}>
                {`${c.name} (${c.detail})`}
              </Button>
            ))}
            <Button type="button" size="sm" variant="ghost" className={CHIP} onClick={() => answer(q.folder, null)}>None of these</Button>
          </>
        )}
      </div>
    </Card>
  );
}

function DetailsCard({ q }: { q: InterviewQuestion }) {
  const { details } = useAnswer();
  const [round, setRound] = useState('');
  const [nextOn, setNextOn] = useState('');
  const ownId = useId();
  const dateId = useId();
  const roundId = useId();
  const picked = (ROUNDS as readonly string[]).includes(round) ? round : null;
  const ready = round.trim() !== '' || nextOn !== '';
  return (
    <Card title={q.text}>
      <div className="grid gap-1.5">
        <p id={roundId}>What round?</p>
        <div role="group" aria-labelledby={roundId} className="flex flex-wrap items-center gap-1.5">
          {ROUNDS.map((r) => (
            <Button key={r} type="button" size="sm" variant={picked === r ? 'secondary' : 'outline'} aria-pressed={picked === r} className={CHIP} onClick={() => setRound(picked === r ? '' : r)}>
              {r}
            </Button>
          ))}
          <label htmlFor={ownId} className="sr-only">Or in your words</label>
          <Input
            id={ownId}
            value={picked ? '' : round}
            maxLength={ROUND_MAX}
            placeholder="Or in your words"
            autoComplete="off"
            onChange={(e) => setRound(e.target.value)}
            className="h-8 w-56 max-sm:h-11"
          />
        </div>
      </div>
      <div className="grid gap-1.5">
        <label htmlFor={dateId}>When’s the next one?</label>
        <Input id={dateId} type="date" value={nextOn} onChange={(e) => setNextOn(e.target.value)} className="h-8 w-44 max-sm:h-11" />
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" className={CHIP} disabled={!ready} onClick={() => details(q.folder, round.trim(), nextOn || null, false)}>
          Save details
        </Button>
        <Button type="button" size="sm" variant="ghost" className={CHIP} onClick={() => details(q.folder, '', null, true)}>Skip</Button>
      </div>
    </Card>
  );
}
