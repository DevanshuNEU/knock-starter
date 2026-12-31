import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '@/shell/app-sidebar';
import { renderWithApp } from '@/test/render';
import NeedsYouPage from './index';

function Page() {
  return (
    <SidebarProvider>
      <AppSidebar />
      <NeedsYouPage />
    </SidebarProvider>
  );
}

function openAlerts() {
  const client = new FixtureClient(buildFixture('job_alerts'));
  const view = renderWithApp(<Page />, { route: '/needs-you', client });
  return Object.assign(view, { client });
}

const section = () => screen.getByRole('region', { name: 'Set up job alerts' });
const rows = () => within(section()).getAllByTestId('job-alert-row');

describe('Set up job alerts', () => {
  it('says what to do, with which address and filters, then the boards by jobs a month, open ones first', async () => {
    openAlerts();
    await screen.findByRole('heading', { name: 'Set up job alerts' });
    expect(screen.getByTestId('ny-alerts-progress')).toHaveTextContent('2 of 6 set');
    expect(section()).toHaveTextContent('Knock cannot read these 6 Workday boards, so their jobs reach Jobs only by email.');
    expect(section()).toHaveTextContent('about 44 jobs a month');
    expect(section()).toHaveTextContent('Sign up on each careers site with you@example.com. Alert filters: United States, software or engineering, daily.');
    expect(rows().map((r) => r.textContent?.split(/\d/)[0])).toEqual(['Harbor Bank', 'Northwind Health', 'GlobexGlobex_Careers site', 'GlobexGlobex_Students site', 'Lumen Labs', 'Quarry']);
    const link = within(rows()[0]!).getByRole('link', { name: 'Open the Harbor Bank careers site in a new tab' });
    expect(link).toHaveAttribute('href', 'https://harbor.wd1.myworkdayjobs.com/Corporate');
    expect(link).toHaveAttribute('target', '_blank');
    expect(rows()[4]).toHaveTextContent('Alert set Mon Nov 9. 4 jobs in so far');
    expect(within(rows()[4]!).queryByRole('link')).toBeNull();
    expect(screen.getByTestId('ny-alerts-reader')).toHaveTextContent('3 alert emails, 6 jobs added to Jobs. 1 alert Knock could not read.');
  });

  it('is never red and never counted', async () => {
    openAlerts();
    await screen.findByRole('heading', { name: 'Set up job alerts' });
    expect(section().querySelector('.text-bad, [data-variant="bad"]')).toBeNull();
  });

  it('a tick moves the row to done at once and is kept; Undo takes it back', async () => {
    const user = userEvent.setup();
    const { client } = openAlerts();
    await screen.findByRole('heading', { name: 'Set up job alerts' });
    await user.click(screen.getByRole('button', { name: 'Mark the Harbor Bank alert set' }));
    await waitFor(() => expect(screen.getByTestId('ny-alerts-progress')).toHaveTextContent('3 of 6 set'));
    await waitFor(async () => expect((await client.jobAlerts()).boards.find((b) => b.company === 'Harbor Bank')?.setAt).not.toBeNull());
    expect(rows()[0]).toHaveTextContent('Northwind Health');
    await user.click(screen.getByRole('button', { name: 'Mark Harbor Bank not set' }));
    await waitFor(() => expect(screen.getByTestId('ny-alerts-progress')).toHaveTextContent('2 of 6 set'));
    await waitFor(async () => expect((await client.jobAlerts()).boards.find((b) => b.company === 'Harbor Bank')?.setAt).toBeNull());
  });

  it('shows nothing when there is no board to set an alert on', async () => {
    renderWithApp(<Page />, { route: '/needs-you', client: new FixtureClient() });
    await screen.findByRole('article', { name: 'Cerebrine' });
    expect(screen.queryByRole('heading', { name: 'Set up job alerts' })).toBeNull();
  });
});
