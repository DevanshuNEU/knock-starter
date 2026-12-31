import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient } from '@tanstack/react-query';
import { ApiError } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import BrowsePage from './index';

/*
 * Check by hand (2026-12-21, nothing is missed): one closed line on Jobs; open, every big company Knock cannot read
 * right now with why, its careers page and when a posting of it last came through. The sample lists three made-up
 * companies: one on Avature, one whose Workday site refuses, one with no careers page on record.
 */

async function open(setup: (c: FixtureClient) => void = () => {}) {
  const client = new FixtureClient(buildFixture('queue'));
  setup(client);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderWithApp(<BrowsePage />, { route: '/browse', client, queryClient });
  await screen.findByRole('heading', { level: 1, name: 'Jobs' });
  return client;
}

const toggle = () => screen.findByRole('button', { name: /^Check by hand/ });

describe('Check by hand on Jobs', () => {
  it('starts closed with the count, and opens to each company with why, its page and its last posting', async () => {
    const user = userEvent.setup();
    await open();
    const button = await toggle();
    expect(button).toHaveTextContent('Check by hand: 3 big companies Knock cannot read right now');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('list', { name: 'Companies to check by hand' })).not.toBeInTheDocument();
    await user.click(button);
    const list = screen.getByRole('list', { name: 'Companies to check by hand' });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    const [avature, refused, none] = items as [HTMLElement, HTMLElement, HTMLElement];
    expect(avature).toHaveTextContent('Examplegiant');
    expect(avature).toHaveTextContent('Knock has no reader for Avature');
    expect(avature).toHaveTextContent('No posting seen yet');
    expect(within(avature).getByRole('link', { name: 'Open the Examplegiant careers page' })).toHaveAttribute('href', 'https://careers.examplegiant.com/jobs');
    expect(refused).toHaveTextContent('Workday has not answered since Dec 14: HTTP 403');
    expect(refused).toHaveTextContent('Last posting Dec 12');
    expect(none).toHaveTextContent('No careers page on record');
    expect(within(none).queryByRole('link')).not.toBeInTheDocument();
    expect(list.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  });

  it('shows no line when there is nothing to check by hand', async () => {
    await open((c) => vi.spyOn(c, 'jobsByHand').mockResolvedValue({ asOf: '2026-11-10T15:14:00Z', companies: [] }));
    await screen.findByRole('list', { name: 'Jobs' });
    await waitFor(() => expect(screen.queryByRole('button', { name: /^Check by hand/ })).not.toBeInTheDocument());
  });

  it('says the list did not load, and tries again', async () => {
    const user = userEvent.setup();
    const client = await open((c) => vi.spyOn(c, 'jobsByHand').mockRejectedValueOnce(new ApiError('network', 'down')));
    const button = await toggle();
    expect(button).toHaveTextContent(/^Check by hand$/);
    await user.click(button);
    expect(screen.getByRole('alert')).toHaveTextContent('The list did not load. Nothing was changed.');
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('list', { name: 'Companies to check by hand' })).toBeInTheDocument();
    expect(client.jobsByHand).toHaveBeenCalledTimes(2);
  });
});
