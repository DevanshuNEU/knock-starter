import { expect, test } from './fixtures';

test('mod+k, type brow, Enter opens the Browserbase company page', async ({ page, consoleErrors }) => {
  await page.goto('/browse');
  await expect(page.getByRole('heading', { level: 1, name: 'Jobs' })).toBeVisible();
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('brow');
  // The search index loads when the box opens (or once the page settles): Enter picks the row once it is there.
  await expect(page.getByRole('option', { name: /Browserbase/ }).first()).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 1, name: 'Browserbase' })).toBeVisible();
  await expect(page.getByRole('group', { name: 'Status' }).getByText('Held: reply')).toBeVisible();
  expect(consoleErrors).toEqual([]);
});
