import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '@/api';
import { renderWithApp } from '@/test/render';
import { ApplyTodayCard } from './apply-today';
import { emptyWords, EVERIFY_SEARCH, everifyAsk, everifySaved, orderLine, postedExact, postedWords, resumePrompt, todayCount, visibleRows } from './apply';
import { TodaySourceContext, type ApplyRow, type ApplyTodayView, type TodaySource } from './source';

const AS_OF = '2026-12-21T15:00:00Z'; // 10:00 in New York

function row(n: number, over: Partial<ApplyRow> = {}): ApplyRow {
  return {
    postingId: 100 + n, title: `Software Engineer ${n}`, url: `https://jobs.example/${n}`, companyId: 10 + n,
    companyName: `Company ${n}`, listAt: '2026-12-21T09:00:00Z', timeKind: 'posted', rank: 'big', fact: 'Big company, 12,000 people', everify: null, freehireSeenAt: null, ...over,
  };
}

function view(over: Partial<ApplyTodayView> = {}): ApplyTodayView {
  return { asOf: AS_OF, rows: [row(1), row(2, { rank: 'everify', fact: 'E-Verify enrolled' })], appliedToday: 2, target: 5, h1bKnown: true, ...over };
}

function source(read: () => Promise<ApplyTodayView>, extra: Partial<TodaySource> = {}): TodaySource {
  return { interviewDetails: async () => [], prepFiles: async () => [], jobSources: async () => ({ asOf: '2026-12-20T15:00:00Z', windowDays: 30, failing: [], off: [], gates: [], comebacks: [] }), applyToday: read, ...extra };
}

function show(read: () => Promise<ApplyTodayView>, extra: Partial<TodaySource> = {}) {
  return renderWithApp(
    <TodaySourceContext.Provider value={source(read, extra)}>
      <ApplyTodayCard />
    </TodaySourceContext.Provider>,
    { route: '/' },
  );
}

const card = () => screen.getByRole('region', { name: 'Apply today' });
const items = () => within(card()).queryAllByRole('listitem');

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('the words', () => {
  it('says when a job was posted in words, never a date code, and what the time is', () => {
    expect(postedWords({ listAt: '2026-12-21T09:00:00Z', timeKind: 'posted' }, AS_OF)).toBe('Posted 6 hours ago');
    expect(postedWords({ listAt: '2026-12-21T14:59:40Z', timeKind: 'posted' }, AS_OF)).toBe('Posted just now');
    expect(postedWords({ listAt: '2026-12-20T09:00:00Z', timeKind: 'posted' }, AS_OF)).toBe('Posted 1 day ago');
    // A board that gives only the day: never an hour count from midnight.
    expect(postedWords({ listAt: '2026-12-21T05:00:00Z', timeKind: 'date' }, AS_OF)).toBe('Posted today');
    expect(postedWords({ listAt: '2026-12-20T05:00:00Z', timeKind: 'date' }, AS_OF)).toBe('Posted yesterday');
    expect(postedWords({ listAt: '2026-12-19T05:00:00Z', timeKind: 'date' }, AS_OF)).toBe('Posted Dec 19');
    // Knock's first sighting is not when it was posted.
    expect(postedWords({ listAt: '2026-12-21T12:00:00Z', timeKind: 'found' }, AS_OF)).toBe('Found 3 hours ago');
    expect(postedExact({ listAt: '2026-12-21T05:00:00Z', timeKind: 'date' })).toBe('Mon Dec 21');
    expect(postedExact({ listAt: '2026-12-21T09:00:00Z', timeKind: 'posted' })).toBe('Mon Dec 21, 04:00');
  });

  it('counts today against the aim, and says how the list is ordered', () => {
    expect(todayCount({ appliedToday: 2, target: 5 })).toBe('2 of 5 today');
    expect(todayCount({ appliedToday: 5, target: 5 })).toBe('5 of 5 today');
    expect(todayCount({ appliedToday: 7, target: 5 })).toBe('7 applied today');
    expect(orderLine(12)).toBe('12 fitting jobs from the last 48 hours. Big companies first, then E-Verify or H-1B history.');
    expect(orderLine(1)).toMatch(/^1 fitting job from/);
  });

  it('builds a prompt that names the company, the role and the job link for a chat with the resume attached', () => {
    const text = resumePrompt(row(1));
    expect(text).toContain('Use only facts that are in it');
    expect(text).toContain('Company: Company 1');
    expect(text).toContain('Role: Software Engineer 1');
    expect(text).toContain('Job link: https://jobs.example/1');
    expect(text).toContain('Posted: Dec 21');
    expect(text).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  });

  it('shows five, then every row once opened', () => {
    const rows = Array.from({ length: 12 }, (_, i) => row(i + 1));
    expect(visibleRows(rows, false)).toEqual({ rows: rows.slice(0, 5), more: 7 });
    expect(visibleRows(rows, true)).toEqual({ rows, more: 7 });
    expect(visibleRows(rows.slice(0, 3), false)).toEqual({ rows: rows.slice(0, 3), more: 0 });
  });

  it('tells nothing new apart from everything answered', () => {
    expect(emptyWords(0).title).toBe('Nothing new in the last 48 hours.');
    expect(emptyWords(3).title).toBe('Nothing left to apply to today.');
  });
});

describe('Apply today', () => {
  it('lists each job with its title linked to the posting, its company, the fact that ranks it and when it went up', async () => {
    show(async () => view());
    expect(await within(card()).findByText('2 of 5 today')).toBeInTheDocument();
    expect(items()).toHaveLength(2);
    const first = items()[0] as HTMLElement;
    expect(within(first).getByRole('link', { name: 'Software Engineer 1' })).toHaveAttribute('href', 'https://jobs.example/1');
    expect(within(first).getByText('Company 1')).toBeInTheDocument();
    expect(within(first).getByText('Big company, 12,000 people')).toBeInTheDocument();
    expect(within(first).getByText('Posted 6 hours ago')).toHaveAttribute('dateTime', '2026-12-21T09:00:00Z');
    expect(within(items()[1] as HTMLElement).getByText('E-Verify enrolled')).toBeInTheDocument();
    expect(within(card()).getByText(orderLine(2))).toBeInTheDocument();
    expect(within(card()).getByRole('link', { name: 'Open Jobs' })).toHaveAttribute('href', '/browse');
    expect(card().textContent).not.toMatch(/\d{4}-\d{2}-\d{2}|posting_id|\b1\d\d\b/);
  });

  it('says when a job came from freehire.me and how long ago it was seen open', async () => {
    show(async () => view({ rows: [row(1, { freehireSeenAt: '2026-12-12T15:00:00Z' }), row(2)] }));
    expect(await within(card()).findByText('From freehire.me, seen open 9 days ago')).toBeInTheDocument();
    expect(within(items()[1] as HTMLElement).queryByText(/freehire/)).not.toBeInTheDocument();
  });

  it('shows five of a long list and "Show 7 more" opens the rest in place', async () => {
    const user = userEvent.setup();
    show(async () => view({ rows: Array.from({ length: 12 }, (_, i) => row(i + 1)) }));
    await within(card()).findByText('2 of 5 today');
    expect(items()).toHaveLength(5);
    await user.click(within(card()).getByRole('button', { name: 'Show 7 more' }));
    expect(items()).toHaveLength(12);
    await user.click(within(card()).getByRole('button', { name: 'Show fewer' }));
    expect(items()).toHaveLength(5);
  });

  it('copies a ready prompt and says Copied in place, then comes back', async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined);
    show(async () => view());
    const button = await within(card()).findByRole('button', { name: 'Copy resume prompt for Software Engineer 1 at Company 1' });
    await user.click(button);
    expect(write).toHaveBeenCalledWith(resumePrompt(row(1)));
    expect(button).toHaveAttribute('data-copied', 'true');
    expect(within(button).getByText('Copied')).toBeInTheDocument();
    await waitFor(() => expect(button).not.toHaveAttribute('data-copied'), { timeout: 3000 });
  });

  it('shows the prompt selected to copy by hand when the browser refuses the clipboard', async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    show(async () => view());
    await user.click(await within(card()).findByRole('button', { name: /^Copy resume prompt for Software Engineer 1/ }));
    const box = await within(card()).findByRole('textbox', { name: 'The prompt to copy' });
    expect(box).toHaveValue(resumePrompt(row(1)));
    expect(within(card()).getByText('Copying did not work. Select the text below and copy it.')).toBeInTheDocument();
    await user.click(within(card()).getByRole('button', { name: 'Close' }));
    expect(within(card()).queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('Mark applied takes the row off at once, counts it, offers Undo, and sends the Jobs page write when the window closes', async () => {
    const user = userEvent.setup();
    const { client } = show(async () => view());
    const sent = vi.spyOn(client, 'markApplied').mockResolvedValue({ postingId: 101, companyId: 11, appliedOn: '2026-12-21', text: 'Saved to Applied.' });
    await user.click(await within(card()).findByRole('button', { name: 'Mark applied, Software Engineer 1 at Company 1' }));
    expect(items()).toHaveLength(1);
    expect(within(card()).getByText('3 of 5 today')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument();
    // Focus moved to the next row's Mark applied, never to the page.
    expect(document.activeElement).toHaveAccessibleName('Mark applied, Software Engineer 2 at Company 2');
    expect(sent).not.toHaveBeenCalled();
    act(() => {
      window.dispatchEvent(new Event('pagehide'));
    });
    await waitFor(() => expect(sent).toHaveBeenCalledTimes(1));
    expect(sent.mock.calls[0]?.[0]).toBe(101);
  });

  it('Undo puts the row back and the count down, and sends nothing', async () => {
    const user = userEvent.setup();
    const { client } = show(async () => view());
    const sent = vi.spyOn(client, 'markApplied');
    await user.click(await within(card()).findByRole('button', { name: /^Mark applied, Software Engineer 1/ }));
    await user.click(await screen.findByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(items()).toHaveLength(2));
    expect(within(card()).getByText('2 of 5 today')).toBeInTheDocument();
    expect(sent).not.toHaveBeenCalled();
  });

  it('empty: nothing new in 48 hours says so and opens the Jobs page', async () => {
    show(async () => view({ rows: [], appliedToday: 0 }));
    expect(await within(card()).findByText('Nothing new in the last 48 hours.')).toBeInTheDocument();
    expect(within(card()).getByRole('link', { name: 'Open Jobs' })).toHaveAttribute('href', '/browse');
    expect(within(card()).getByText('0 of 5 today')).toBeInTheDocument();
  });

  it('empty after he answered every new job says that instead', async () => {
    show(async () => view({ rows: [], appliedToday: 4 }));
    expect(await within(card()).findByText('Nothing left to apply to today.')).toBeInTheDocument();
  });

  it('partial: with no H-1B list it says H-1B history did not rank the list', async () => {
    show(async () => view({ h1bKnown: false }));
    expect(await within(card()).findByText(/The H-1B list is not built yet, so H-1B history does not rank this list/)).toBeInTheDocument();
    expect(items()).toHaveLength(2);
  });

  it('loading: a skeleton, shown only after 250 ms by its class', async () => {
    show(() => new Promise<ApplyTodayView>(() => {}));
    const skel = await within(card()).findByRole('status', { name: 'Loading Apply today' });
    expect(skel).toHaveClass('skel');
  });

  it('error: says what failed and why, and Reload the list reads it again', async () => {
    const user = userEvent.setup();
    let calls = 0;
    show(async () => {
      calls += 1;
      if (calls === 1) throw new ApiError('conflict', 'The store could not be read.');
      return view();
    });
    const alert = await within(card()).findByRole('alert');
    expect(alert).toHaveTextContent('Apply today could not load.');
    expect(alert).toHaveTextContent('The store could not be read.');
    await user.click(within(alert).getByRole('button', { name: 'Reload the list' }));
    expect(await within(card()).findByText('2 of 5 today')).toBeInTheDocument();
  });

  it('error when Knock does not answer: says so and how to fix it', async () => {
    show(async () => {
      throw new ApiError('network', 'Knock did not answer.');
    });
    const alert = await within(card()).findByRole('alert');
    expect(alert).toHaveTextContent('Start Knock, then reload the list.');
  });
});

describe('Check E-Verify (job plan step 7)', () => {
  const unknownView = () => view({ rows: [row(1, { rank: 'other', fact: '40 people', everify: null }), row(2, { rank: 'everify', fact: 'E-Verify enrolled', everify: 'enrolled' })] });

  it('says it in plain words', () => {
    expect(everifyAsk('Moonlake AI', true)).toBe('\u201cMoonlake AI\u201d is copied. Paste it in the search, then record what it shows.');
    expect(everifyAsk('Moonlake AI', false)).toBe('Search for \u201cMoonlake AI\u201d, then record what it shows.');
    expect(everifySaved('Moonlake AI', 'not_enrolled')).toBe('Saved. Moonlake AI is not enrolled in E-Verify.');
  });

  it('offers the public search only where Knock has no E-Verify answer', async () => {
    show(async () => unknownView());
    const link = await within(card()).findByRole('link', { name: 'Check E-Verify for Company 1, opens the public search' });
    expect(link).toHaveAttribute('href', EVERIFY_SEARCH);
    expect(link).toHaveAttribute('target', '_blank');
    expect(within(card()).queryByRole('link', { name: /Check E-Verify for Company 2/ })).toBeNull();
  });

  it('copies the name, records his answer once, and reads the list again', async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined);
    const recordEverify = vi.fn(async () => undefined);
    const read = vi.fn(async () => unknownView());
    show(read, { recordEverify });
    const link = await within(card()).findByRole('link', { name: /Check E-Verify for Company 1/ });
    link.addEventListener('click', (e) => e.preventDefault()); // the test browser opens no tab
    await user.click(link);
    expect(write).toHaveBeenCalledWith('Company 1');
    const ask = await within(card()).findByRole('group', { name: 'E-Verify for Company 1' });
    expect(await within(ask).findByText(everifyAsk('Company 1', true))).toBeInTheDocument();
    const reads = read.mock.calls.length;
    await user.click(within(ask).getByRole('button', { name: 'Mark enrolled' }));
    await waitFor(() => expect(recordEverify).toHaveBeenCalledWith(11, 'enrolled'));
    expect(recordEverify).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(reads));
  });

  it('says where to search when the clipboard is refused, and Close puts it away', async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    show(async () => unknownView(), { recordEverify: async () => undefined });
    const link = await within(card()).findByRole('link', { name: /Check E-Verify for Company 1/ });
    link.addEventListener('click', (e) => e.preventDefault());
    await user.click(link);
    const ask = await within(card()).findByRole('group', { name: 'E-Verify for Company 1' });
    expect(within(ask).getByText(everifyAsk('Company 1', false))).toBeInTheDocument();
    await user.click(within(ask).getByRole('button', { name: 'Close' }));
    expect(within(card()).queryByRole('group', { name: 'E-Verify for Company 1' })).toBeNull();
  });

  it('a failed save says what happened and what to do', async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined);
    show(async () => unknownView(), { recordEverify: async () => { throw new Error('There is no company 11.'); } });
    const link = await within(card()).findByRole('link', { name: /Check E-Verify for Company 1/ });
    link.addEventListener('click', (e) => e.preventDefault());
    await user.click(link);
    const ask = await within(card()).findByRole('group', { name: 'E-Verify for Company 1' });
    await user.click(within(ask).getByRole('button', { name: 'Mark not enrolled' }));
    expect(await within(ask).findByRole('alert')).toHaveTextContent('Knock could not save that: There is no company 11. Reload Today and record it again.');
  });
});
