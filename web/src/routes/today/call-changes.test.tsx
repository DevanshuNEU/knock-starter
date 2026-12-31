import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { renderWithApp } from '@/test/render';
import { CallChanges } from './call-changes';
import { isIdle, stripOf, type TodayData } from './data';
import { TodaySourceContext, type CallChangeRow, type TodaySource } from './source';

const CANCEL: CallChangeRow = {
  changeId: 7, companyId: 12, companyName: 'brightwell.example', kind: 'cancel', oldOn: '2026-12-22', oldWhen: 'Tue Dec 22',
  newAt: null, newOn: null, newWhen: null, signal: 'their_reply', signalLabel: 'Their reply', revision: 1,
};
const MOVE: CallChangeRow = {
  ...CANCEL, changeId: 8, companyName: 'Northwind Books', kind: 'move', newAt: '2026-12-23T19:00:00Z', newOn: '2026-12-23',
  newWhen: 'Wed Dec 23 2pm', signal: 'calendar', signalLabel: 'Calendar notice',
};

function source(over: Partial<TodaySource> = {}): TodaySource {
  return {
    interviewDetails: async () => [], prepFiles: async () => [],
    jobSources: async () => ({ asOf: '2026-12-22T06:00:00Z', windowDays: 30, failing: [], off: [], gates: [], comebacks: [] }),
    applyToday: async () => ({ asOf: '2026-12-22T06:00:00Z', rows: [], appliedToday: 0, target: 5, h1bKnown: true }), ...over,
  };
}

function rows(changes: CallChangeRow[], src: TodaySource = source()) {
  return renderWithApp(
    <TodaySourceContext.Provider value={src}>
      <CallChanges changes={changes} />
    </TodaySourceContext.Provider>,
    { route: '/' },
  );
}

describe('calls cancelled or moved', () => {
  it('a cancel reads in one line, and Keep as cancelled and Not right save his choice', async () => {
    const decideCallChange = vi.fn(async () => undefined);
    rows([CANCEL], source({ decideCallChange }));
    const list = within(screen.getByRole('list', { name: 'Calls cancelled or moved in your mail' }));
    expect(list.getByText(/^Call cancelled:/)).toHaveTextContent('Call cancelled: brightwell.example, Tue Dec 22');
    expect(list.getByText('Their reply. Keep as cancelled clears the date.')).toBeVisible();
    fireEvent.click(list.getByRole('button', { name: 'Keep as cancelled for brightwell.example' }));
    await waitFor(() => expect(decideCallChange).toHaveBeenCalledWith(7, 'keep', 1));
    fireEvent.click(list.getByRole('button', { name: 'The change for brightwell.example is not right' }));
    await waitFor(() => expect(decideCallChange).toHaveBeenCalledWith(7, 'dismiss', 1));
  });

  it('a move shows the new date, and a move with no time says so', () => {
    rows([MOVE, { ...MOVE, changeId: 9, companyName: 'Lumen', newAt: null, newOn: null, newWhen: null }]);
    const [moved, open] = screen.getAllByText(/^Call moved:/);
    expect(moved).toHaveTextContent('Call moved: Northwind Books, Tue Dec 22 to Wed Dec 23 2pm');
    expect(screen.getByRole('button', { name: 'Keep new date for Northwind Books' })).toBeVisible();
    expect(open).toHaveTextContent('Call moved: Lumen, Tue Dec 22, no new time yet');
    expect(screen.getByText('Calendar notice. Keep as moved clears the date until a new time comes.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Keep as moved for Lumen' })).toBeVisible();
  });

  it('a refused choice says why and how to go on', async () => {
    const decideCallChange = vi.fn(async () => { throw new Error('That change was already kept.'); });
    rows([CANCEL], source({ decideCallChange }));
    fireEvent.click(screen.getByRole('button', { name: 'Keep as cancelled for brightwell.example' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Knock could not save that: That change was already kept. Reload Today and choose again.');
  });

  it('nothing shows with no change, and a waiting change keeps Today from idle and counts in the strip', () => {
    const { container } = rows([]);
    expect(container.querySelector('ul')).toBeNull();
    const data = {
      asOf: '2026-12-22T06:00:00Z', replies: [], imports: [], interviews: [], olderInterviews: 0,
      calls: { weekStart: '2026-12-21', weekEnd: '2026-12-27', week: 0, allTime: 0, channels: [] }, newCalls: [],
      callChanges: [CANCEL], drafts: { ready: 0, pass: 0, warn: 0, blocked: 0, total: 0, first: null },
      holds: { back: { emails: 0, companies: 0 }, parked: { emails: 0, companies: 0 } }, needsHoldEmail: 0, sites: { asOf: '2026-12-22T06:00:00Z', windowDays: 30, failing: [], off: [], gates: [], comebacks: [] }, jobs: [],
    } satisfies TodayData;
    expect(isIdle(data)).toBe(false);
    expect(isIdle({ ...data, callChanges: [] })).toBe(true);
    expect(stripOf(data).iv.sub).toBe('1 call change to confirm');
  });
});
