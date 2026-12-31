import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError, type PostsView } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture, companyId } from '@/api/fixture/data';
import { renderWithApp } from '@/test/render';
import PostsPage from './index';

/*
 * The Posts page (#341): founders' hiring posts from DMtheFounder and the X links he pastes. He reads the fit posts,
 * opens the founder on X, sends a DM by hand and marks the post. The sample's clock is 2026-11-10 15:14 UTC.
 */

function withView(change: (v: PostsView) => void) {
  const db = buildFixture('default');
  change(db.posts);
  return new FixtureClient(db);
}

async function open(client = new FixtureClient()) {
  const view = renderWithApp(<PostsPage />, { route: '/posts', client });
  await screen.findByRole('heading', { level: 1, name: 'Posts' });
  return view;
}

const fitList = () => screen.getByRole('list', { name: 'Posts that fit' });
const fitRows = () => within(fitList()).getAllByRole('listitem');
const rowOf = (title: string) => {
  const row = within(fitList()).getByText(title).closest('li');
  if (!row) throw new Error(`No row for ${title}`);
  return row;
};

describe('the Posts page', () => {
  it('lists the fit posts newest first with skipped ones last, and keeps Other closed until asked', async () => {
    const user = userEvent.setup();
    await open();
    await waitFor(() => expect(fitRows()).toHaveLength(5));
    const titles = fitRows().map((li) => within(li).getByRole('heading').textContent);
    expect(titles).toEqual([
      'Founding Engineer',
      'We are hiring our next engineers in SF',
      'Backend Engineer',
      'Looking for a few people to help us grow in the new year',
      'Full Stack Engineer',
    ]);
    expect(within(rowOf('Full Stack Engineer')).getByRole('status')).toHaveTextContent('Skipped');

    expect(screen.queryByRole('list', { name: 'Other posts' })).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: 'Other posts (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggle);
    const other = screen.getByRole('list', { name: 'Other posts' });
    expect(within(other).getAllByRole('listitem')).toHaveLength(2);
    expect(within(other).getByText('Not one of your roles (designer).')).toBeInTheDocument();
    expect(within(other).getByText('Outside the US: Lagos.')).toBeInTheDocument();
  });

  it('shows who posted it and where to reach them, each link in a new tab', async () => {
    await open();
    const row = await waitFor(() => rowOf('Founding Engineer'));
    const handle = within(row).getByRole('link', { name: '@madeupfounder' });
    expect(handle).toHaveAttribute('href', 'https://x.com/madeupfounder');
    expect(handle).toHaveAttribute('target', '_blank');
    expect(handle).toHaveAttribute('rel', expect.stringContaining('noreferrer'));
    expect(within(row).getByRole('link', { name: 'Open post' })).toHaveAttribute('href', 'https://x.com/madeupfounder/status/1863000000000000001');
    expect(within(row).getByRole('link', { name: 'DMtheFounder page' })).toHaveAttribute('href', 'https://dmthefounder.com/roles/browserbase-founding-engineer');
    expect(within(row).getByRole('link', { name: 'Browserbase' })).toHaveAttribute('href', 'https://browserbase.com');
    expect(within(row).getByRole('link', { name: 'Knock knows this company' })).toHaveAttribute('href', `/companies/${companyId('Browserbase')}`);
    expect(row).toHaveTextContent('Pavel Madeup, Founder and CEO');
    expect(row).toHaveTextContent('San Francisco');
    expect(row).toHaveTextContent('posted 42 min ago');
    expect(within(row).getByText(/DM me with one thing you built/)).toBeInTheDocument();

    // A pasted post has no DMtheFounder page, and a website without a scheme still links.
    expect(within(rowOf('We are hiring our next engineers in SF')).queryByRole('link', { name: 'DMtheFounder page' })).toBeNull();
    expect(within(rowOf('Backend Engineer')).getByRole('link', { name: 'Tessellate' })).toHaveAttribute('href', 'https://tessellate.dev');
    expect(within(rowOf('Backend Engineer')).queryByRole('link', { name: 'Knock knows this company' })).toBeNull();
  });

  it('shows the warning on a copy of another post and on a post that names none of his roles', async () => {
    await open();
    await waitFor(() => expect(fitRows()).toHaveLength(5));
    expect(within(rowOf('We are hiring our next engineers in SF')).getByText("Copy of @madeupfounder's post.")).toBeInTheDocument();
    expect(within(rowOf('Looking for a few people to help us grow in the new year')).getByText('No software role named in the post.')).toBeInTheDocument();
    expect(within(rowOf('Founding Engineer')).queryByText(/Copy of/)).toBeNull();
  });

  it('DM sent sends the mark and the row shows it, and Undo takes it back to new', async () => {
    const user = userEvent.setup();
    const { client } = await open();
    const mark = vi.spyOn(client, 'markPost');
    await waitFor(() => expect(fitRows()).toHaveLength(5));
    await user.click(within(rowOf('Founding Engineer')).getByRole('button', { name: 'DM sent' }));
    expect(mark).toHaveBeenCalledWith(501, 'dm_sent', expect.objectContaining({ requestId: expect.any(String) }));
    expect(within(rowOf('Founding Engineer')).getByRole('status')).toHaveTextContent('DM sent');
    expect(within(rowOf('Founding Engineer')).queryByRole('button', { name: 'Skip' })).toBeNull();

    await user.click(within(rowOf('Founding Engineer')).getByRole('button', { name: 'Undo' }));
    expect(mark).toHaveBeenLastCalledWith(501, 'new', expect.objectContaining({ requestId: expect.any(String) }));
    expect(await within(rowOf('Founding Engineer')).findByRole('button', { name: 'DM sent' })).toBeInTheDocument();
  });

  it('Skip moves the post to the end of the list', async () => {
    const user = userEvent.setup();
    const { client } = await open();
    const mark = vi.spyOn(client, 'markPost');
    await waitFor(() => expect(fitRows()).toHaveLength(5));
    await user.click(within(rowOf('Founding Engineer')).getByRole('button', { name: 'Skip' }));
    expect(mark).toHaveBeenCalledWith(501, 'skipped', expect.objectContaining({ requestId: expect.any(String) }));
    await waitFor(() => expect(within(fitRows()[3] as HTMLElement).getByRole('heading')).toHaveTextContent('Founding Engineer'));
  });

  it('a pasted link goes to Knock, and a refusal shows its line under the box', async () => {
    const user = userEvent.setup();
    const { client } = await open();
    const clip = vi.spyOn(client, 'clipPost');
    const box = screen.getByRole('textbox', { name: 'Paste a link to a post on X' });

    await user.type(box, 'https://example.com/jobs');
    await user.click(screen.getByRole('button', { name: 'Add post' }));
    expect(clip).toHaveBeenCalledWith('https://example.com/jobs', expect.objectContaining({ requestId: expect.any(String) }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Paste a link to one post on X.');
    expect(box).toHaveValue('https://example.com/jobs');

    await user.clear(box);
    await user.type(box, 'https://twitter.com/rhea_k/status/1863000000000000099?s=20');
    await user.click(screen.getByRole('button', { name: 'Add post' }));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(await within(fitList()).findByRole('link', { name: '@rhea_k' })).toBeInTheDocument();
    expect(screen.getByText("Added @rhea_k's post.")).toBeInTheDocument();
  });

  it('shows the line X gave when it would not show the post', async () => {
    const user = userEvent.setup();
    class Private extends FixtureClient {
      override clipPost(): Promise<never> {
        return Promise.reject(new ApiError('blocked', 'X would not show that post. It may be deleted or private.'));
      }
    }
    await open(new Private());
    await user.type(screen.getByRole('textbox', { name: 'Paste a link to a post on X' }), 'https://x.com/a/status/1');
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('X would not show that post. It may be deleted or private.');
  });

  it('lists the searches on X as links that open in a new tab', async () => {
    await open();
    const searches = await screen.findByRole('navigation', { name: 'Searches on X' });
    const links = within(searches).getAllByRole('link');
    expect(links.map((a) => a.textContent)).toEqual(['Founding engineer', "I'm hiring, DM me", 'New grad']);
    for (const a of links) {
      expect(a).toHaveAttribute('href', expect.stringMatching(/^https:\/\/x\.com\/search\?q=/));
      expect(a).toHaveAttribute('target', '_blank');
      expect(a).toHaveAttribute('rel', expect.stringContaining('noreferrer'));
    }
  });

  it('says when DMtheFounder was last checked', async () => {
    await open();
    expect(await screen.findByText('DMtheFounder checked 12 min ago')).toBeInTheDocument();
  });

  it('says plainly when DMtheFounder has not been read yet', async () => {
    await open(withView((v) => (v.poll = null)));
    expect(await screen.findByText('DMtheFounder has not been read yet.')).toBeInTheDocument();
  });

  it('shows a failed read as a failure, with what went wrong', async () => {
    await open(withView((v) => (v.poll = { at: '2026-11-10T15:04:00Z', ok: false, line: 'leads: DMtheFounder read failed: HTTP Error 503: Service Unavailable' })));
    const failed = await screen.findByText('The last DMtheFounder read failed, 10 min ago.');
    expect(failed.closest('[data-poll]')).toHaveTextContent('HTTP Error 503: Service Unavailable. Knock tries again every 30 minutes.');
    expect(screen.queryByText(/DMtheFounder checked/)).toBeNull();
  });

  it('says how the list fills up when there are no posts, and keeps the paste box', async () => {
    renderWithApp(<PostsPage />, { route: '/posts', client: new FixtureClient(buildFixture('empty')) });
    expect(await screen.findByText('No founder posts yet.')).toBeInTheDocument();
    expect(screen.getByText('Knock reads DMtheFounder every 30 minutes. Paste a post from X to add one.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Paste a link to a post on X' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Other posts/ })).toBeNull();
  });
});
