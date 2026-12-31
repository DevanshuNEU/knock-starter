import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import type { ReviewItem } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import NeedsYouPage from './index';
import { FIRST_ROWS, byCost, givenWords } from './moved-boards';

async function openMoved(db = buildFixture('review')) {
  const user = userEvent.setup();
  const client = new FixtureClient(db);
  const view = renderWithApp(<NeedsYouPage />, { route: '/needs-you', client });
  await screen.findByRole('heading', { level: 2, name: /^Job boards that moved/ });
  return Object.assign(view, { client, user });
}

const group = () => screen.getByRole('region', { name: /^Job boards that moved/ });
const row = (name: string) => within(group()).getByRole('article', { name });
const show = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole('button', { name: 'Show boards' }));

afterEach(() => {
  toast.dismiss();
});

describe('Job boards that moved', () => {
  it('is one collapsed group with its count, never red, never in Needs you or the notes', async () => {
    const { user, container } = await openMoved();
    expect(screen.getByRole('heading', { level: 2, name: 'Job boards that moved 3' })).toBeInTheDocument();
    expect(within(group()).queryByRole('article')).not.toBeInTheDocument();
    expect(within(group()).getByText(/2 of the 3 gave fitting jobs before/)).toBeInTheDocument();
    // The red Needs you block still counts only what truly needs him.
    expect(screen.getByRole('heading', { level: 2, name: 'Needs you 3' })).toBeInTheDocument();
    await show(user);
    expect(within(group()).getAllByRole('article').map((a) => within(a).getByRole('heading').textContent)).toEqual([
      'Kestrelwave', 'Lumora', 'Pinecrest Health',
    ]);
    const red = [...group().querySelectorAll('[class*="-bad"], [data-variant="bad"]')];
    expect(red).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Show notes' }));
    const notes = screen.getByRole('region', { name: 'Notes from Knock' });
    expect(within(notes).queryByText('Kestrelwave')).not.toBeInTheDocument();
    expect(container.textContent).not.toMatch(/[\u2013\u2014\u00b7]/u);
  });

  it('shows the old board, what went wrong, what a check by hand found, the cost and where to look', async () => {
    const { user } = await openMoved();
    await show(user);
    const k = row('Kestrelwave');
    expect(within(k).getByText('4 fitting jobs a month')).toBeInTheDocument();
    expect(within(k).getByText('jobs.ashbyhq.com/kestrelwave')).toBeInTheDocument();
    expect(within(k).getByText(/The board address answers 404, not found\./)).toBeInTheDocument();
    expect(within(k).getByText(/^Checked by hand: A Greenhouse board/)).toBeInTheDocument();
    expect(within(k).getByRole('link', { name: 'Open the company site' })).toHaveAttribute('href', 'https://kestrelwave.example');
    expect(within(k).getByRole('link', { name: 'Search for its careers page' }).getAttribute('href')).toMatch(/^https:\/\/www\.google\.com\/search\?q=Kestrelwave/);
    // Two dead boards on one company are one item, each board on its own line; no site means no site link.
    const p = row('Pinecrest Health');
    expect(within(p).getAllByRole('listitem')).toHaveLength(2);
    expect(within(p).getByText('No fitting jobs in its last month')).toBeInTheDocument();
    expect(within(p).queryByRole('link', { name: 'Open the company site' })).not.toBeInTheDocument();
  });

  it('a pasted board link is saved, the item leaves and the link shows under what you gave this week', async () => {
    const { user, client } = await openMoved();
    const answer = vi.spyOn(client, 'answerMoved');
    await show(user);
    await user.type(within(row('Kestrelwave')).getByLabelText('New careers link'), 'job-boards.greenhouse.io/kestrelwave');
    await user.click(within(row('Kestrelwave')).getByRole('button', { name: 'Use this link' }));
    expect(await screen.findByText('Board saved')).toBeInTheDocument();
    expect(answer).toHaveBeenCalledWith(expect.any(Number), { answer: 'link', url: 'job-boards.greenhouse.io/kestrelwave' }, 1, expect.anything());
    await waitFor(() => expect(within(group()).queryByRole('article', { name: 'Kestrelwave' })).not.toBeInTheDocument());
    const given = screen.getByRole('region', { name: /^Links you gave this week/ });
    expect(within(given).getByText('Greenhouse board kestrelwave saved. Knock reads it on the next board read.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Job boards that moved 2' })).toBeInTheDocument();
  });

  it('a link it cannot use says why next to the field and keeps the item', async () => {
    const { user } = await openMoved();
    await show(user);
    const k = row('Kestrelwave');
    await user.click(within(k).getByRole('button', { name: 'Use this link' }));
    expect(within(k).getByRole('alert')).toHaveTextContent("Paste the company's careers link first");
    await user.type(within(k).getByLabelText('New careers link'), 'https://jobs.ashbyhq.com/kestrelwave');
    await user.click(within(k).getByRole('button', { name: 'Use this link' }));
    expect(await within(k).findByRole('alert')).toHaveTextContent('That is the address that stopped working');
    expect(within(k).getByLabelText('New careers link')).toHaveValue('https://jobs.ashbyhq.com/kestrelwave');
    expect(within(k).getByLabelText('New careers link')).toHaveAttribute('aria-invalid', 'true');
  });

  it('Stopped hiring or closed asks once, takes his words, and stops the board', async () => {
    const { user, client } = await openMoved();
    const answer = vi.spyOn(client, 'answerMoved');
    await show(user);
    const l = row('Lumora');
    await user.click(within(l).getByRole('button', { name: 'Stopped hiring or closed' }));
    expect(within(l).getByText('Knock stops reading this board and keeps its record. Nothing is deleted.')).toBeInTheDocument();
    await user.click(within(l).getByRole('button', { name: 'Cancel' }));
    expect(within(l).queryByRole('button', { name: 'Stop the board' })).not.toBeInTheDocument();
    await user.click(within(l).getByRole('button', { name: 'Stopped hiring or closed' }));
    await user.type(within(l).getByLabelText('What you saw (optional)'), 'Acquired in November');
    await user.click(within(l).getByRole('button', { name: 'Stop the board' }));
    expect(await screen.findByText('Board stopped')).toBeInTheDocument();
    expect(answer).toHaveBeenCalledWith(expect.any(Number), { answer: 'stopped', said: 'Acquired in November' }, 1, expect.anything());
    await waitFor(() => expect(within(group()).queryByRole('article', { name: 'Lumora' })).not.toBeInTheDocument());
  });

  it('Not now puts it away until the day it comes back', async () => {
    const { user } = await openMoved();
    await show(user);
    await user.click(within(row('Pinecrest Health')).getByRole('button', { name: 'Not now' }));
    expect(await screen.findByText(/^Back on \w{3} \w{3} \d+$/)).toBeInTheDocument();
    await waitFor(() => expect(within(group()).queryByRole('article', { name: 'Pinecrest Health' })).not.toBeInTheDocument());
  });

  it('a link to #moved-boards opens the group', async () => {
    renderWithApp(<NeedsYouPage />, { route: '/needs-you#moved-boards', client: new FixtureClient(buildFixture('review')) });
    expect(await screen.findByRole('article', { name: 'Kestrelwave' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hide boards' })).toBeInTheDocument();
  });

  it(`lists the first ${FIRST_ROWS}, the costliest first, then Show all`, async () => {
    const db = buildFixture('review');
    const k = db.needsYou.open.find((r) => r.company.name === 'Kestrelwave') as ReviewItem;
    for (let i = 0; i < 30; i += 1) {
      db.needsYou.open.push({ ...structuredClone(k), id: 90_000 + i, company: { ...k.company, name: `Moved ${String(i).padStart(2, '0')}` } });
    }
    const { user } = await openMoved(db);
    expect(screen.getByRole('heading', { level: 2, name: 'Job boards that moved 33' })).toBeInTheDocument();
    await show(user);
    expect(within(group()).getAllByRole('article')).toHaveLength(FIRST_ROWS);
    await user.click(screen.getByRole('button', { name: 'Show all 33' }));
    expect(within(group()).getAllByRole('article')).toHaveLength(33);
  });

  it('sorts by fitting jobs, then name, and words every state of a given link', () => {
    const db = buildFixture('review');
    const moved = db.needsYou.open.filter((r) => r.kind === 'board_moved');
    expect(byCost(moved).map((r) => r.company.name)).toEqual(['Kestrelwave', 'Lumora', 'Pinecrest Health']);
    const g = { reviewId: 1, company: 'Kestrelwave', companyId: 1, at: '2026-12-22T16:00:00Z', result: 'board', system: 'Ashby', token: 'kw', url: 'https://jobs.ashbyhq.com/kw' } as const;
    expect(givenWords({ ...g, state: 'read', openJobs: 12, fitting: 3 })).toBe('Ashby board kw: 12 open jobs, 3 fit you.');
    expect(givenWords({ ...g, state: 'failed', openJobs: null, fitting: null })).toMatch(/first read failed/);
    expect(givenWords({ ...g, result: 'watched', system: null, token: null, state: 'watched', openJobs: null, fitting: null })).toMatch(/^Careers page saved/);
    expect(givenWords({ ...g, result: 'merge', state: 'merge', openJobs: 5, fitting: 1 })).toMatch(/merge question is open/);
  });
});
