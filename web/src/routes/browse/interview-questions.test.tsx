import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { queryKeys } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture, type Scenario } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import BrowsePage from './index';

/*
 * Interviewing (#349) on the page Knock opens on. A mock interview folder in the vault asks one short question per
 * company. Only his Yes closes the company as Interviewing; his No is remembered; after a Yes the same card asks the
 * round and the next date, both skippable. The `interviewing` sample asks about Lumen Labs and about two Quarry records.
 */

const card = (name: RegExp | string) => screen.getByRole('group', { name });

async function open(scenario: Scenario = 'interviewing') {
  const client = new FixtureClient(buildFixture(scenario));
  const answer = vi.spyOn(client, 'answerInterview');
  const details = vi.spyOn(client, 'saveInterviewDetails');
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderWithApp(<BrowsePage />, { route: '/browse', client, queryClient });
  await screen.findByRole('heading', { level: 1, name: 'Jobs' });
  return { client, queryClient, answer, details };
}

describe('Interviewing questions on Jobs', () => {
  beforeEach(() => {
    window.localStorage.clear();
    act(() => {
      toast.dismiss();
    });
  });

  it('shows one short question with Yes and No, and closes nothing by itself', async () => {
    const { answer } = await open();
    const lumen = within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs?' }));
    expect(lumen.getByRole('button', { name: 'Yes' })).toBeInTheDocument();
    expect(lumen.getByRole('button', { name: 'No' })).toBeInTheDocument();
    expect(lumen.getByText('Yes closes Lumen Labs and stops every email there.')).toBeInTheDocument();
    expect(answer).not.toHaveBeenCalled();
  });

  it('asks which one when two companies share the name', async () => {
    await open();
    const quarry = within(await screen.findByRole('group', { name: 'Interviewing at Quarry? Which one?' }));
    expect(quarry.getByRole('button', { name: 'Quarry (2 people, emailed)' })).toBeInTheDocument();
    expect(quarry.getByRole('button', { name: 'Quarry, Inc. (1 person, not emailed yet)' })).toBeInTheDocument();
    expect(quarry.getByRole('button', { name: 'None of these' })).toBeInTheDocument();
  });

  it('shows nothing when no folder asks', async () => {
    await open('queue');
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Interviewing at/ })).not.toBeInTheDocument());
  });

  it('Yes closes the company, then asks the round and the next date and saves them', async () => {
    const user = userEvent.setup();
    const { answer, details } = await open();
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs?' })).getByRole('button', { name: 'Yes' }));
    expect(answer).toHaveBeenCalledWith('lumen', 9101, expect.anything());
    const follow = within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs' }));
    expect(follow.getByText('What round?')).toBeInTheDocument();
    expect(follow.getByLabelText('When’s the next one?')).toBeInTheDocument();
    await user.click(follow.getByRole('button', { name: 'Technical' }));
    expect(follow.getByRole('button', { name: 'Technical' })).toHaveAttribute('aria-pressed', 'true');
    await user.type(follow.getByLabelText('When’s the next one?'), '2026-12-19');
    await user.click(follow.getByRole('button', { name: 'Save details' }));
    expect(details).toHaveBeenCalledWith('lumen', { round: 'Technical', nextOn: '2026-12-19', skip: false }, expect.anything());
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Interviewing at Lumen Labs/ })).not.toBeInTheDocument());
  });

  it('takes the round in his own words, and typing never sets off a page key', async () => {
    const user = userEvent.setup();
    const { client, details } = await open();
    const check = vi.spyOn(client, 'checkNow');
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs?' })).getByRole('button', { name: 'Yes' }));
    const follow = within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs' }));
    await user.type(follow.getByLabelText('Or in your words'), 'system design with a staff engineer');
    await user.click(follow.getByRole('button', { name: 'Save details' }));
    expect(details).toHaveBeenCalledWith('lumen', { round: 'system design with a staff engineer', nextOn: null, skip: false }, expect.anything());
    expect(check).not.toHaveBeenCalled();
  });

  it('lets him skip the round and the date', async () => {
    const user = userEvent.setup();
    const { details } = await open();
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs?' })).getByRole('button', { name: 'Yes' }));
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs' })).getByRole('button', { name: 'Skip' }));
    expect(details).toHaveBeenCalledWith('lumen', { round: '', nextOn: null, skip: true }, expect.anything());
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Interviewing at Lumen Labs/ })).not.toBeInTheDocument());
  });

  it('No is remembered: the card goes, no follow-up shows, and it is not asked again', async () => {
    const user = userEvent.setup();
    const { client, queryClient, answer, details } = await open();
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Lumen Labs?' })).getByRole('button', { name: 'No' }));
    expect(answer).toHaveBeenCalledWith('lumen', null, expect.anything());
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Interviewing at Lumen Labs/ })).not.toBeInTheDocument());
    expect(screen.queryByText('What round?')).not.toBeInTheDocument();
    await act(() => queryClient.invalidateQueries({ queryKey: queryKeys.interviews }));
    expect((await client.interviewQuestions()).questions.map((q) => q.folder)).toEqual(['quarry']);
    expect(screen.queryByRole('group', { name: /^Interviewing at Lumen Labs/ })).not.toBeInTheDocument();
    expect(details).not.toHaveBeenCalled();
  });

  it('picking one of two closes that one; None of these is a no', async () => {
    const user = userEvent.setup();
    const { answer } = await open();
    await user.click(within(await screen.findByRole('group', { name: 'Interviewing at Quarry? Which one?' })).getByRole('button', { name: 'None of these' }));
    expect(answer).toHaveBeenCalledWith('quarry', null, expect.anything());
    await waitFor(() => expect(screen.queryByRole('group', { name: /^Interviewing at Quarry/ })).not.toBeInTheDocument());
    expect(card('Interviewing at Lumen Labs?')).toBeInTheDocument();
  });
});
