import { expect, test } from './fixtures';

test('app loads on 5173 with no console errors', async ({ page, consoleErrors }) => {
  await page.goto('/');
  // The brand row reads "K" (the tile) then "Knock"; Knock opens on Today.
  await expect(page.locator('[data-slot="sidebar"]').getByText(/^KKnock$/)).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: /waiting on you\./ })).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

const views: Array<[path: string, heading: string]> = [
  ['/browse', 'Jobs'],
  ['/outbox', 'Outbox'],
  ['/outbox/1', 'Outbox'],
  ['/needs-you', 'Needs you'],
  ['/no-go', 'No-go list'],
  ['/no-go/people', 'No-go list'],
  ['/companies/1', 'Company'],
  ['/done', 'Done'],
];

for (const [path, heading] of views) {
  test(`${path} loads inside the shell with no console errors`, async ({ page, consoleErrors }) => {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await expect(page.getByText('Sample data. Nothing is saved.')).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });
}

test('/ opens Today and the old /today lands there, keeping the query', async ({ page, consoleErrors }) => {
  // The empty scenario: no reply, draft or interview, so the answer says no reply waits.
  await page.goto('/?scenario=empty');
  await expect(page).toHaveURL(/\/\?scenario=empty$/);
  await expect(page.getByRole('heading', { level: 1, name: /^No reply is waiting on you\./ })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Drafts waiting for you' })).toContainText('No drafts to approve.');
  await page.goto('/today?scenario=empty');
  await expect(page).toHaveURL(/\/\?scenario=empty$/);
  await expect(page.getByRole('heading', { level: 1, name: /^No reply is waiting on you\./ })).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('Proposals, LinkedIn, Progress, Wins and Pipeline, and unknown paths open Jobs', async ({ page, consoleErrors }) => {
  for (const path of ['/proposals', '/linkedin', '/progress', '/wins', '/pipeline', '/nowhere']) {
    await page.goto(path);
    await expect(page).toHaveURL(/\/browse$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Jobs' })).toBeVisible();
  }
  expect(consoleErrors).toEqual([]);
});

test('g then o moves to the Outbox', async ({ page }) => {
  await page.goto('/browse');
  await expect(page.getByRole('heading', { level: 1, name: 'Jobs' })).toBeVisible();
  await page.keyboard.press('g');
  await page.keyboard.press('o');
  await expect(page).toHaveURL(/\/outbox/);
});
