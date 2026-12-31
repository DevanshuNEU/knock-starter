import { act, fireEvent, screen, within } from '@testing-library/react';
import { ApiError, type ApproveAllView, type ApproveRun, type OutboxItem } from '@/api';
import { FixtureClient } from '@/api/fixture/client';
import { buildFixture } from '@/api/fixture/data';
import { AppShell } from '@/shell/app-shell';
import { renderWithApp } from '@/test/render';
import { cleanDrafts } from './approve-batch';
import OutboxPage from './index';
import { useApproveBatch } from './use-approve-batch';

function Probe({ drafts }: { drafts: OutboxItem[] }) {
  const approve = useApproveBatch();
  return (
    <button type="button" onClick={() => approve(drafts)}>
      Go
    </button>
  );
}

/** The Outbox with the sidebar (it owns the Z key) and a button that queues the clean drafts as they are now. */
async function setup(before?: (client: FixtureClient) => void) {
  const db = buildFixture();
  const client = new FixtureClient(db);
  const drafts = structuredClone(cleanDrafts(db.outbox.items, () => false));
  expect(drafts.length).toBeGreaterThan(2);
  before?.(client);
  renderWithApp(
    <>
      <AppShell />
      <OutboxPage />
      <Probe drafts={drafts} />
    </>,
    { route: '/outbox', client },
  );
  await screen.findByRole('group', { name: 'Sender' });
  if (before) return { client, db, drafts }; // a run is polled on the real clock
  // Only the undo window and Query's notifications are timed; the page loaded on the real clock.
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] });
  return { client, db, drafts };
}

const findRow = (name: string) => screen.queryByText(name, { selector: 'b' })?.closest<HTMLElement>('[role="option"]') ?? null;
const groupOf = (name: string) => findRow(name)?.closest('[data-group]')?.getAttribute('data-group');
const liveUndos = () => screen.queryAllByRole('button', { name: 'Undo' }).filter((b) => b.closest('[data-sonner-toast]')?.getAttribute('data-removed') !== 'true');
const toastText = () => [...document.querySelectorAll('[data-sonner-toast]')].map((t) => t.textContent ?? '').join('|');
const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const strip = () => screen.queryByRole('region', { name: 'Approve all' });
const go = () => fireEvent.click(screen.getByRole('button', { name: 'Go' }));

afterEach(async () => {
  if (vi.isFakeTimers()) {
    await act(() => vi.runOnlyPendingTimersAsync());
    vi.useRealTimers();
  }
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe('useApproveBatch', () => {
  it('queues one write: one Undo toast, the rows stay drafts, and nothing is sent yet', async () => {
    const { client, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    go();
    await settle();
    for (const d of drafts) expect(groupOf(d.person.name)).toBe('review');
    expect(liveUndos()).toHaveLength(1);
    expect(toastText()).toContain(`Approving ${drafts.length} drafts.`);
    expect(toastText()).not.toContain('Approved');
    expect(strip()).toBeNull();
    expect(approve).not.toHaveBeenCalled();
  });

  it('after 8 seconds one request carries every draft at the revision it showed, and the store decides what shows', async () => {
    const { client, db, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    go();
    await settle(8000);
    await settle(1000);
    expect(approve).toHaveBeenCalledTimes(1);
    expect(approve).toHaveBeenCalledWith(drafts.map((d) => [d.messageId, d.revision]), expect.objectContaining({ requestId: expect.any(String) }), db.outbox.asOf);
    for (const d of drafts) expect(groupOf(d.person.name)).toBe('approved');
    expect(within(strip()!).getByText(`Approved ${drafts.length} drafts.`)).toBeInTheDocument();
  });

  it('a request that fails says so and leaves every row a draft', async () => {
    const { client, drafts } = await setup();
    vi.spyOn(client, 'approveAll').mockRejectedValue(new ApiError('not_allowed', 'Knock is still approving the last batch.'));
    go();
    await settle(8000);
    await settle(1000);
    expect(toastText()).toContain('Knock is still approving the last batch.');
    expect(strip()).toBeNull();
    for (const d of drafts) expect(groupOf(d.person.name)).toBe('review');
  });

  it('Undo drops the whole batch: nothing is approved and the rows come back', async () => {
    const { client, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    go();
    await settle();
    fireEvent.click(liveUndos()[0]!);
    await settle(8000);
    expect(approve).not.toHaveBeenCalled();
    for (const d of drafts) expect(groupOf(d.person.name)).toBe('review');
  });

  it('Z undoes the batch', async () => {
    const { client, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    go();
    await settle();
    fireEvent.keyDown(document.body, { key: 'z' });
    await settle(8000);
    expect(approve).not.toHaveBeenCalled();
    for (const d of drafts) expect(groupOf(d.person.name)).toBe('review');
  });

  it('a draft that changed is not approved: the rest are, and the strip names it with the reason', async () => {
    const { db, drafts } = await setup();
    const newer = drafts[0]!;
    go();
    await settle();
    db.outbox.items.find((i) => i.messageId === newer.messageId)!.revision += 1; // Claude saved a newer version while the window ran
    await settle(8000);
    await settle(1000);
    const s = strip()!;
    expect(within(s).getByText(`Approved ${drafts.length - 1} of ${drafts.length}.`)).toBeInTheDocument();
    fireEvent.click(within(s).getByRole('button', { name: '1 not approved' }));
    const row = within(s).getByRole('button', { name: new RegExp(newer.person.name) });
    expect(row).toHaveTextContent('The draft changed since you loaded it.');
    fireEvent.click(row);
    await settle(200);
    expect(findRow(newer.person.name)).toHaveAttribute('aria-selected', 'true');
    expect(groupOf(newer.person.name)).toBe('review');
    for (const d of drafts.slice(1)) expect(groupOf(d.person.name)).toBe('approved');
  });

  it('a page that is closing sends the batch as it goes', async () => {
    const { client, db, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll').mockReturnValue(new Promise(() => {}));
    go();
    await settle();
    await act(async () => {
      window.dispatchEvent(new Event('pagehide'));
    });
    expect(approve).toHaveBeenCalledTimes(1);
    expect(approve).toHaveBeenCalledWith(drafts.map((d) => [d.messageId, d.revision]), expect.objectContaining({ keepalive: true }), db.outbox.asOf);
  });

  it('S on a draft inside the window skips it and takes it out of the batch: the others still approve', async () => {
    const { client, db, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    go();
    await settle();
    const skipped = drafts[0]!;
    fireEvent.click(findRow(skipped.person.name)!);
    await settle(200);
    fireEvent.keyDown(document.body, { key: 's' });
    await settle(8000);
    await settle(1000);
    expect(approve.mock.calls.map((c) => c[0])).toEqual([drafts.slice(1).map((d) => [d.messageId, d.revision])]);
    // A skipped email lives in Closed, which the list keeps collapsed: it is in neither Drafts nor Approved.
    expect(groupOf(skipped.person.name)).toBeUndefined();
    for (const d of drafts.slice(1)) expect(db.outbox.items.find((i) => i.messageId === d.messageId)!.state).toBe('approved');
  });

  it('A on a draft inside the window approves it alone, once, and the batch goes on without it', async () => {
    const { client, drafts } = await setup();
    const all = vi.spyOn(client, 'approveAll');
    const one = vi.spyOn(client, 'approve');
    go();
    await settle();
    const own = drafts[0]!;
    fireEvent.click(findRow(own.person.name)!);
    await settle(200);
    fireEvent.keyDown(document.body, { key: 'a' });
    await settle(8000);
    await settle(1000);
    expect(one.mock.calls.map((c) => c[0])).toEqual([own.messageId]);
    expect(all.mock.calls.map((c) => c[0])).toEqual([drafts.slice(1).map((d) => [d.messageId, d.revision])]);
  });

  it('text typed inside the window keeps that draft out: what he ticked is not what it says now', async () => {
    const { client, drafts } = await setup();
    const approve = vi.spyOn(client, 'approveAll');
    const typed = drafts[0]!;
    fireEvent.click(findRow(typed.person.name)!);
    await settle(200);
    go();
    await settle();
    fireEvent.change(screen.getByRole('textbox', { name: 'Subject' }), { target: { value: 'another subject' } });
    await settle(8000);
    expect(approve.mock.calls.map((c) => c[0])).toEqual([drafts.slice(1).map((d) => [d.messageId, d.revision])]);
  });
});

describe('the run', () => {
  const run = (r: Partial<ApproveRun>): ApproveAllView => ({
    run: { id: 'run-1', state: 'running', total: 4954, done: 1200, approved: 1200, refused: [], startedAt: '2026-11-10T14:00:00Z', ...r },
  });

  it('shows the count the store has, counts up, stops on his click and then reads the list again', async () => {
    let now = run({});
    const { client } = await setup((c) => vi.spyOn(c, 'approveAllStatus').mockImplementation(() => Promise.resolve(now)));
    const stop = vi.spyOn(client, 'stopApproveAll').mockImplementation(() => Promise.resolve(now));
    const s = await screen.findByRole('region', { name: 'Approve all' });
    expect(within(s).getByText('Approved 1,200 of 4,954')).toBeInTheDocument();
    expect(within(s).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '1200');
    expect(screen.queryByRole('group', { name: 'Approve clean drafts' })).toBeNull();
    now = run({ done: 1400, approved: 1400 });
    expect(await within(s).findByText('Approved 1,400 of 4,954', undefined, { timeout: 3000 })).toBeInTheDocument();
    fireEvent.click(within(s).getByRole('button', { name: 'Stop' }));
    expect(stop).toHaveBeenCalledTimes(1);
    expect(within(s).getByRole('button', { name: 'Stopping' })).toBeDisabled();
    const list = vi.spyOn(client, 'outbox');
    now = run({ state: 'stopped', done: 1400, approved: 1400 });
    expect(await within(s).findByText('Stopped. Approved 1,400 of 4,954. The rest are still drafts.', undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(list).toHaveBeenCalled();
    expect(screen.getByRole('group', { name: 'Approve clean drafts' })).toBeInTheDocument();
  });

  it('Dismiss puts a finished run away for good', async () => {
    await setup((c) => vi.spyOn(c, 'approveAllStatus').mockResolvedValue(run({ state: 'interrupted' })));
    const s = await screen.findByRole('region', { name: 'Approve all' });
    expect(within(s).getByText(/^Knock restarted before it finished\./)).toBeInTheDocument();
    fireEvent.click(within(s).getByRole('button', { name: 'Dismiss' }));
    expect(strip()).toBeNull();
    expect(window.localStorage.getItem('outreach.outbox.approve-run-dismissed')).toBe('run-1');
  });
});
