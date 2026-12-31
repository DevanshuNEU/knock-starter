import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture, type Scenario } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import BrowsePage from './index';

/*
 * Sent outside Knock (#354) on the page Knock opens on. People he emailed by hand become one question, in groups.
 * Add makes a group known to Knock; Dismiss puts it away for good. Groups that are probably not job contacts are folded
 * away but still his to answer. The `own_sent` sample has Lumen Labs, quarry.example, and two folded groups.
 */

const QUESTION = 'You emailed 5 people outside Knock since Nov 3. Add them so Knock never cold-emails them?';

async function open(scenario: Scenario = 'own_sent') {
  const client = new FixtureClient(buildFixture(scenario));
  const answer = vi.spyOn(client, 'answerOwnSent');
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderWithApp(<BrowsePage />, { route: '/browse', client, queryClient });
  await screen.findByRole('heading', { level: 1, name: 'Jobs' });
  return { client, answer };
}

describe('Sent outside Knock on Jobs', () => {
  beforeEach(() => {
    window.localStorage.clear();
    act(() => {
      toast.dismiss();
    });
  });

  it('test_panel_copy_is_one_sentence: one question, the groups, and nothing saved by itself', async () => {
    const { answer } = await open();
    const card = within(await screen.findByRole('group', { name: QUESTION }));
    expect(QUESTION.split('. ')).toHaveLength(2); // one statement, one question
    expect(card.getByText('Lumen Labs')).toBeInTheDocument();
    expect(card.getByText('2 people, last emailed Dec 2')).toBeInTheDocument();
    expect(card.getByText('cto@lumen.example, lead@lumen.example')).toBeInTheDocument();
    expect(card.getByRole('button', { name: 'Add Lumen Labs' })).toBeInTheDocument();
    expect(card.getByRole('button', { name: 'Dismiss Lumen Labs' })).toBeInTheDocument();
    expect(answer).not.toHaveBeenCalled();
  });

  it('test_panel_absent_when_nothing_unknown', async () => {
    await open('queue');
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Sent outside Knock' })).not.toBeInTheDocument());
    expect(screen.queryByText(/outside Knock since/)).not.toBeInTheDocument();
  });

  it('Add sends that group, and the group goes', async () => {
    const user = userEvent.setup();
    const { answer } = await open();
    const card = within(await screen.findByRole('group', { name: QUESTION }));
    await user.click(card.getByRole('button', { name: 'Add Lumen Labs' }));
    expect(answer).toHaveBeenCalledWith(['company:9201'], true, expect.anything());
    await waitFor(() => expect(screen.queryByText('Lumen Labs')).not.toBeInTheDocument());
    expect(screen.getByText('quarry.example')).toBeInTheDocument();
  });

  it('Dismiss sends that group, and the group goes', async () => {
    const user = userEvent.setup();
    const { answer } = await open();
    const card = within(await screen.findByRole('group', { name: QUESTION }));
    await user.click(card.getByRole('button', { name: 'Dismiss quarry.example' }));
    expect(answer).toHaveBeenCalledWith(['domain:quarry.example'], false, expect.anything());
    await waitFor(() => expect(screen.queryByText('quarry.example')).not.toBeInTheDocument());
  });

  it('folds probably-not-job groups away; they offer only Dismiss, one by one or all at once', async () => {
    const user = userEvent.setup();
    const { answer } = await open();
    const card = within(await screen.findByRole('group', { name: QUESTION }));
    const summary = card.getByText('Probably not job contacts (2)');
    expect(card.getByRole('button', { name: 'Dismiss yahoo.example', hidden: true })).not.toBeVisible();
    await user.click(summary);
    expect(card.getByRole('button', { name: 'Dismiss yahoo.example' })).toBeVisible();
    expect(card.queryByRole('button', { name: 'Add yahoo.example' })).not.toBeInTheDocument();
    expect(card.getAllByText('No company to add them to.')).toHaveLength(2);
    await user.click(card.getByRole('button', { name: 'Dismiss all 2' }));
    expect(answer).toHaveBeenCalledWith(['domain:yahoo.example', 'domain:example.edu'], false, expect.anything());
    await waitFor(() => expect(screen.queryByText('Probably not job contacts (2)')).not.toBeInTheDocument());
  });
});
