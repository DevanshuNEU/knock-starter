import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { useLocation, useNavigate } from 'react-router';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { usePendingWrite } from '@/pending/pending';
import { AppShell } from '@/shell/app-shell';
import { resetKnock } from '@/shell/k-tile';
import { renderWithApp } from '@/test/render';

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname + location.search}</p>;
}

/** Queues one undoable write and moves around, so the tests can watch flushes and undo. */
function Writer({ commit }: { commit: () => Promise<unknown> }) {
  const write = usePendingWrite();
  const navigate = useNavigate();
  return (
    <>
      <button
        type="button"
        onClick={() => write({ id: 'approve:1', label: 'Approved Omar Haddad', afterCommit: 'Approved.', patches: [], commit })}
      >
        queue
      </button>
      <button type="button" onClick={() => navigate('/outbox?sel=12', { replace: true })}>
        select 12
      </button>
      <textarea aria-label="Body" />
    </>
  );
}

const press = (key: string, init: KeyboardEventInit = {}, target: Element = document.body) =>
  fireEvent.keyDown(target, { key, ...init });
const where = () => screen.getByTestId('where').textContent;
// The breadcrumb's current page also has the link role, so sidebar lookups stay in the sidebar.
const sidebar = () => document.querySelector<HTMLElement>('[data-slot="sidebar"]') ?? document.body;
const nav = (name: RegExp) => within(sidebar()).getByRole('link', { name });
const ready = () => screen.findByTestId('sender-dot');

async function shell(route = '/browse', client = new FixtureClient()) {
  const view = renderWithApp(
    <>
      <AppShell />
      <Where />
    </>,
    { route, client },
  );
  await ready();
  return view;
}

beforeEach(() => {
  window.localStorage.clear();
});

describe('AppShell sidebar', () => {
  it('is branded Knock, with a K in the logo square', async () => {
    await shell();
    expect(within(sidebar()).getByText('K')).toHaveClass('bg-brand', 'text-brand-foreground');
    const brand = sidebar().querySelector<HTMLElement>('[data-slot="sidebar-header"] .font-semibold');
    expect(brand).toHaveTextContent('KKnock');
    expect(within(sidebar()).queryByText('Outreach')).toBeNull();
    expect(within(sidebar()).getByText('K')).toHaveAttribute('aria-hidden', 'true');
  });

  it('knocks the K tile once on first load, and not when the shell mounts again', async () => {
    resetKnock();
    const first = await shell();
    expect(within(sidebar()).getByText('K')).toHaveClass('knock');
    first.unmount();
    await shell();
    expect(within(sidebar()).getByText('K')).not.toHaveClass('knock');
  });

  it('tells hover from the current view: a soft hover, a brand bar and icon on the current one', async () => {
    await shell('/outbox');
    const current = nav(/^Outbox/);
    expect(current).toHaveAttribute('aria-current', 'page');
    expect(current).toHaveClass('hover:bg-sidebar-accent/60', 'aria-[current=page]:bg-sidebar-accent');
    expect(current.className).toContain('aria-[current=page]:before:bg-brand');
    expect(current.className).toContain('before:inset-y-1.5');
    expect(current.className).toContain('before:w-0.5');
    expect(current.className).toContain('aria-[current=page]:[&>svg]:text-brand');
  });

  it('shows the counts by each view', async () => {
    await shell();
    const outbox = nav(/^Outbox/);
    const replies = within(outbox).getByText('1');
    expect(replies.closest('[data-slot="badge"]')).toHaveAttribute('data-variant', 'ok');
    expect(within(outbox).getByText('7')).toBeInTheDocument();
    expect(within(outbox).getByText('7').closest('[data-slot="badge"]')).toBeNull();

    // Only what truly needs him is counted (the two items that hold up an email), and the count is red.
    const review = within(nav(/^Needs you/)).getByText('2');
    expect(review.closest('[data-slot="badge"]')).toHaveAttribute('data-variant', 'bad');
    fireEvent.click(screen.getByText('More'));
    expect(within(nav(/^No-go/)).getByText('31')).toBeInTheDocument();
    expect(within(nav(/^Done/)).getByText('5')).toBeInTheDocument();
  });

  it('lists Applied under More with how many jobs he applied to, and no count at zero', async () => {
    class Applied extends FixtureClient {
      override async shell() {
        return { ...(await super.shell()), appliedCount: 12 };
      }
    }
    await shell('/browse', new Applied());
    fireEvent.click(screen.getByText('More'));
    const lists = within(sidebar()).getByRole('navigation', { name: 'More' });
    const applied = within(lists).getByRole('link', { name: /^Applied/ });
    expect(applied).toHaveAttribute('href', '/applied');
    expect(await within(applied).findByText('12')).toBeInTheDocument();
  });

  it('shows no Applied count when he has applied to nothing', async () => {
    await shell();
    fireEvent.click(screen.getByText('More'));
    expect(nav(/^Applied/)).toHaveTextContent(/^Applied$/);
  });

  it('lists Posts after Outbox with how many fit posts he has not marked', async () => {
    await shell();
    const views = within(sidebar()).getByRole('navigation', { name: 'Views' });
    const links = within(views).getAllByRole('link');
    expect(links[3]).toHaveAttribute('href', '/posts');
    await waitFor(() => expect(links[3]).toHaveAccessibleName('Posts, 3 new posts'));
    expect(within(links[3] as HTMLElement).getByText('3')).toBeInTheDocument();
  });

  it('shows no Posts count when every fit post is marked', async () => {
    const db = buildFixture('default');
    db.posts.fit = db.posts.fit.map((p) => ({ ...p, status: 'dm_sent' as const }));
    await shell('/browse', new FixtureClient(db));
    await waitFor(() => expect(nav(/^Posts/)).toHaveTextContent(/^Posts$/));
  });

  it('g f goes to Posts', async () => {
    await shell();
    press('g');
    press('f');
    await waitFor(() => expect(where()).toBe('/posts'));
  });

  it('links Today to /, where Knock opens, and marks Jobs active on /browse', async () => {
    await shell();
    expect(nav(/^Today/)).toHaveAttribute('href', '/');
    expect(nav(/^Jobs/)).toHaveAttribute('aria-current', 'page');
    expect(screen.getByText('More').closest('details')).not.toHaveAttribute('open');
  });

  it('names what each count means for screen readers', async () => {
    await shell();
    expect(nav(/^Outbox/)).toHaveAccessibleName('Outbox, 1 reply to handle, 7 drafts to review');
    await waitFor(() => expect(nav(/^Needs you/)).toHaveAccessibleName('Needs you, 2 open'));
  });

  it('shows no Needs you count when nothing needs him', async () => {
    class NotesOnly extends FixtureClient {
      override async shell() {
        return { ...(await super.shell()), openReviewItems: 0 };
      }
    }
    await shell('/browse', new NotesOnly());
    await waitFor(() => expect(nav(/^Outbox/)).toHaveAccessibleName(/^Outbox, /));
    expect(nav(/^Needs you/)).toHaveTextContent(/^Needs you$/);
    expect(nav(/^Needs you/)).toHaveAccessibleName('Needs you');
  });

  it('lists only the pages he uses: no LinkedIn, Results, Progress, Wins or Pipeline', async () => {
    await shell();
    const names = (label: string) =>
      within(within(sidebar()).getByRole('navigation', { name: label }))
        .getAllByRole('link')
        .map((l) => l.textContent?.replace(/\d+/g, '').trim());
    expect(names('Views')).toEqual(['Today', 'Jobs', 'Outbox', 'Posts', 'Needs you']);
    fireEvent.click(screen.getByText('More'));
    expect(names('More')).toEqual(['Applied', 'Done', 'No-go']);
    expect(within(sidebar()).queryByRole('navigation', { name: 'Results' })).toBeNull();
    for (const gone of ['/linkedin', '/progress', '/wins', '/pipeline']) {
      expect(sidebar().querySelector(`a[href="${gone}"]`)).toBeNull();
    }
  });

  it('shows only sender state in the footer', async () => {
    await shell();
    expect(screen.getByTestId('sender-dot').closest('[data-slot="sidebar-footer"]')).toHaveTextContent(/^Sending$/);
  });

  it('sends a slow ring out of the sender dot while running, and not otherwise', async () => {
    const view = await shell();
    expect(screen.getByTestId('sender-dot')).toHaveClass('ripple');
    expect(screen.getByTestId('sender-dot')).not.toHaveClass('animate-pulse');
    view.unmount();
    await shell('/browse', new FixtureClient(buildFixture('hard_block')));
    expect(screen.getByTestId('sender-dot')).not.toHaveClass('ripple');
  });

  it('names a hard block in red in the footer', async () => {
    await shell('/browse', new FixtureClient(buildFixture('hard_block')));
    expect(screen.getByText('Paused: hard block')).toBeInTheDocument();
    expect(screen.getByTestId('sender-dot')).toHaveClass('bg-bad-dot');
  });

  it('marks the current view with aria-current', async () => {
    await shell('/outbox/12');
    expect(nav(/^Outbox/)).toHaveAttribute('aria-current', 'page');
    expect(nav(/^Jobs/)).not.toHaveAttribute('aria-current');
  });

  it('g then o goes to the Outbox, and every g chord goes to its view', async () => {
    await shell();
    expect(nav(/^Jobs/)).toHaveAttribute('aria-current', 'page');

    press('g');
    press('o');
    expect(where()).toBe('/outbox');
    expect(nav(/^Outbox/)).toHaveAttribute('aria-current', 'page');

    const chords: [string, string][] = [
      ['n', '/needs-you'],
      ['x', '/no-go'],
      ['d', '/done'],
      ['a', '/applied'],
      ['b', '/browse'],
    ];
    for (const [key, path] of chords) {
      press('g');
      press(key);
      expect(where()).toBe(path);
    }
    // Today, LinkedIn, Progress, Wins and Pipeline are gone, so their chords go nowhere.
    for (const key of ['t', 'l', 'p', 'w', 'i']) {
      press('g');
      press(key);
      expect(where()).toBe('/browse');
    }
  });

  it('escape goes back, after leaving a text field first', async () => {
    renderWithApp(
      <>
        <AppShell />
        <Where />
        <Writer commit={vi.fn(() => Promise.resolve())} />
      </>,
      { route: '/browse' },
    );
    await ready();
    press('g');
    press('o');
    expect(where()).toBe('/outbox');

    const body = screen.getByRole('textbox', { name: 'Body' });
    body.focus();
    press('Escape', {}, body);
    expect(body).not.toHaveFocus();
    expect(where()).toBe('/outbox');

    press('Escape');
    expect(where()).toBe('/browse');
  });

  it('mod+b collapses the sidebar once', async () => {
    const { container } = await shell();
    const sidebar = container.querySelector('[data-slot="sidebar"]');
    expect(sidebar).toHaveAttribute('data-state', 'expanded');
    press('b', { ctrlKey: true });
    expect(sidebar).toHaveAttribute('data-state', 'collapsed');
    press('b', { ctrlKey: true });
    expect(sidebar).toHaveAttribute('data-state', 'expanded');
  });

  it('a late rebuild drives no banner in the shell', async () => {
    await shell();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('lists the last company pages opened under Recent', async () => {
    const client = new FixtureClient();
    const index = await client.searchIndex();
    const [first, second, third, fourth] = index.companies;
    if (!first || !second || !third || !fourth) throw new Error('the fixture has companies');
    window.localStorage.setItem('outreach.recent', JSON.stringify([second.id, first.id, third.id, fourth.id]));
    await shell(`/companies/${first.id}`, client);

    // The page just opened goes first, without a duplicate, and only three stay.
    expect(JSON.parse(window.localStorage.getItem('outreach.recent') ?? '[]')).toEqual([first.id, second.id, third.id]);
    // The names come from the search index, read once the page has settled.
    const recent = await screen.findByRole('navigation', { name: 'Recent companies' });
    const links = await within(recent).findAllByRole('link');
    expect(links.map((a) => a.textContent)).toEqual([first.name, second.name, third.name]);
    expect(links[0]).toHaveAttribute('aria-current', 'page');
    expect(links[1]).toHaveAttribute('href', `/companies/${second.id}`);
    expect(screen.getByRole('navigation', { name: 'breadcrumb' })).toHaveTextContent(`Companies${first.name}`);
  });
});

describe('AppShell top bar', () => {
  it('shows the view in the breadcrumb, the freshness and the sample badge', async () => {
    await shell('/no-go/people');
    expect(screen.getByRole('navigation', { name: 'breadcrumb' })).toHaveTextContent('No-go list');
    expect(screen.getByText('Updated 10:14')).toBeInTheDocument();
    expect(screen.getByText('Sample data. Nothing is saved.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
  });

  it('hides the sample badge for a live client', async () => {
    const client = new FixtureClient();
    Object.defineProperty(client, 'source', { value: 'live' });
    await shell('/browse', client);
    expect(screen.queryByText('Sample data. Nothing is saved.')).toBeNull();
  });
});

describe('AppShell keys and pending writes', () => {
  async function withWriter(route = '/browse') {
    const commit = vi.fn(() => Promise.resolve());
    renderWithApp(
      <>
        <AppShell />
        <Where />
        <Writer commit={commit} />
      </>,
      { route },
    );
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'queue' }));
    await screen.findByText('Approved Omar Haddad');
    return commit;
  }

  it('z typed in a textarea does not undo', async () => {
    const commit = await withWriter();
    const body = screen.getByRole('textbox', { name: 'Body' });
    body.focus();
    press('z', {}, body);
    press('g');
    press('o');
    await waitFor(() => expect(commit).toHaveBeenCalledTimes(1));
  });

  it('z outside a field undoes the last write', async () => {
    const commit = await withWriter();
    press('z');
    press('g');
    press('o');
    expect(where()).toBe('/outbox');
    await act(() => Promise.resolve());
    expect(commit).not.toHaveBeenCalled();
  });

  it('changing ?sel= does not flush, changing view does', async () => {
    const commit = await withWriter('/outbox');
    fireEvent.click(screen.getByRole('button', { name: 'select 12' }));
    expect(where()).toBe('/outbox?sel=12');
    await act(() => Promise.resolve());
    expect(commit).not.toHaveBeenCalled();

    press('g');
    press('n');
    expect(where()).toBe('/needs-you');
    await waitFor(() => expect(commit).toHaveBeenCalledTimes(1));
    expect((await screen.findAllByText('Approved.')).length).toBeGreaterThan(0);
  });
});
