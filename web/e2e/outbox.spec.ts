import { expect, test } from './fixtures';

test('the Outbox shows the sending strip and the drafts', async ({ page, consoleErrors }) => {
  await page.goto('/outbox');
  const strip = page.getByRole('region', { name: 'Sending today' });
  await expect(strip.getByText('Running')).toBeVisible();
  await expect(strip.getByText('20 of 30 sent')).toBeVisible();
  // Each account on its own line under it.
  const accounts = strip.getByRole('list', { name: 'Accounts' });
  await expect(accounts.getByRole('listitem').first()).toHaveText('knockfakemain9@gmail.com20 of 30 today');
  await expect(accounts.getByRole('listitem').last()).toHaveText('knockfakerest@gmail.comreading replies only');
  // One line; the limit and the ramp are behind Details.
  await strip.getByRole('button', { name: 'Details about sending today' }).click();
  await expect(page.getByRole('dialog', { name: 'Details about sending today' }).getByText('Level 2 of 9, 30 a day')).toBeVisible();
  await expect(page.getByText('Kenji Watanabe', { exact: true })).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('arriving opens the first reply, and j moves the selection', async ({ page, consoleErrors }) => {
  await page.goto('/outbox');
  await expect(page.getByText('Kenji Watanabe', { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/outbox\/2001$/);
  // The URL changes before React commits the new selection; the next key reads the committed one.
  await expect(page.getByRole('option', { selected: true })).toContainText('Priya Natarajan');
  await page.keyboard.press('j');
  // Drafts he can approve come first; Kenji's blocked draft is under "Blocked, fix first".
  await expect(page).toHaveURL(/\/outbox\/2004$/);
  await expect(page.getByRole('option', { selected: true })).toContainText('Dana Whitcomb');
  await expect(page.getByText('Blocked, fix first (2)')).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('many sent emails: the Sent group renders only what is on screen', async ({ page, consoleErrors }) => {
  await page.goto('/outbox?scenario=many_sent');
  const sent = page.getByRole('listbox', { name: 'Sent' });
  await expect(sent.getByRole('option').first()).toBeAttached();
  const rendered = await sent.getByRole('option').count();
  expect(rendered).toBeGreaterThan(0);
  expect(rendered).toBeLessThan(100);
  expect(consoleErrors).toEqual([]);
});

test('a blocked draft explains itself on Approve', async ({ page, consoleErrors }) => {
  await page.goto('/outbox/2002');
  const approve = page.getByRole('button', { name: 'Approve', exact: true });
  await expect(approve).toHaveAttribute('aria-disabled', 'true');
  await approve.hover();
  await expect(page.getByRole('tooltip')).toContainText("Blocked: near-identical to Ava Moreno's draft. Edit, then approve.");
  expect(consoleErrors).toEqual([]);
});

test('a approves a clean draft with Undo, and z takes it back', async ({ page, consoleErrors }) => {
  await page.goto('/outbox/2006');
  await expect(page.getByRole('heading', { level: 2, name: 'Omar Haddad' })).toBeVisible();
  await page.keyboard.press('a');
  await expect(page.getByText('Approved Omar Haddad. Sends about 10:55 ET.')).toBeVisible();
  // Approving moves on to the next draft (Sara); Omar settles into Approved.
  await expect(page.getByRole('option', { selected: true })).toContainText('Sara Lindqvist');
  const omar = page.getByRole('option').filter({ hasText: 'Omar Haddad' });
  await expect(omar).toContainText('Approved');
  await page.keyboard.press('z');
  await expect(omar).toContainText('Draft');
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('a reply shows the hold alert', async ({ page, consoleErrors }) => {
  await page.goto('/outbox/2001');
  await expect(page.getByText('Browserbase is on hold')).toBeVisible();
  await expect(page.getByRole('link', { name: /Open in Gmail/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0);
  expect(consoleErrors).toEqual([]);
});

test('an approved batch says what the store has, and stays until he dismisses it', async ({ page, consoleErrors }) => {
  await page.goto('/outbox');
  const bar = page.getByRole('group', { name: 'Approve clean drafts' });
  await bar.getByRole('button', { name: 'Review 5' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Approve 3' }).click();
  const strip = page.getByRole('region', { name: 'Approve all' });
  await expect(strip.getByText('Approved 3 drafts.')).toBeVisible({ timeout: 15_000 }); // after the 8 second Undo
  await expect(bar.getByText('2 ready to approve')).toBeVisible();
  await strip.getByRole('button', { name: 'Dismiss' }).click();
  await expect(strip).toBeHidden();
  expect(consoleErrors).toEqual([]);
});

test('the Approve bar reviews the drafts he may tick, and Undo takes the batch back', async ({ page, consoleErrors }) => {
  await page.goto('/outbox');
  const bar = page.getByRole('group', { name: 'Approve clean drafts' });
  // 3 clean and 2 with a warning; the 2 blocked drafts stay out.
  await expect(bar.getByText('5 ready to approve')).toBeVisible();
  await expect(bar.getByText('3 clean, 2 with warnings.')).toBeVisible();
  await page.screenshot({ path: '../.context/approve-bar.png' });

  await bar.getByRole('button', { name: 'Review 5' }).click();
  const dialog = page.getByRole('dialog'); // its title follows the ticks, so it is found by role alone
  await expect(dialog.getByRole('heading', { name: 'Approve 3 drafts' })).toBeVisible();
  await page.screenshot({ path: '../.context/approve-dialog.png' });

  await dialog.getByRole('checkbox', { name: 'Select all' }).click();
  await expect(dialog.getByRole('heading', { name: 'Approve 5 drafts' })).toBeVisible();
  await dialog.getByRole('checkbox').nth(1).click();
  await expect(dialog.getByRole('heading', { name: 'Approve 4 drafts' })).toBeVisible();
  await page.screenshot({ path: '../.context/approve-dialog-warned.png' });

  await dialog.getByRole('button', { name: 'Approve 4' }).click();
  await expect(page.getByText('Approving 4 drafts.')).toBeVisible();
  await expect(bar).toBeHidden(); // one batch at a time, and every row is still a draft
  await page.screenshot({ path: '../.context/approve-toast.png' });

  await page.keyboard.press('z');
  await expect(bar.getByText('5 ready to approve')).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('Send next and Send now sit beside Approve, and Send now asks one line first', async ({ page, consoleErrors }) => {
  await page.goto('/outbox/2006');
  await expect(page.getByRole('heading', { level: 2, name: 'Omar Haddad' })).toBeVisible();
  const footer = page.locator('footer').filter({ has: page.getByRole('button', { name: 'Approve' }) });
  await expect(footer.getByRole('button', { name: 'Send next' })).toBeVisible();
  await expect(footer.getByRole('button', { name: 'Send now' })).toBeVisible();
  await page.screenshot({ path: '../.context/send-now/outbox-draft-buttons.png' });

  await footer.getByRole('button', { name: 'Send now' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm.getByText('Send this now, outside the normal hours?')).toBeVisible();
  await page.screenshot({ path: '../.context/send-now/outbox-send-now-confirm.png', animations: 'disabled' });
  await confirm.getByRole('button', { name: 'Keep it in line' }).click();
  await expect(confirm).toBeHidden();

  // An approved email: Send now moves it to the next run, and the line says so.
  await page.goto('/outbox/2009');
  await expect(page.getByRole('heading', { level: 2, name: 'Jordan Price' })).toBeVisible();
  await page.getByRole('button', { name: 'Send now' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Send now' }).click();
  await expect(page.getByRole('status', { name: 'Send priority' })).toHaveText('Send now. Sends on the next run');
  await expect(page.getByRole('button', { name: 'Send in the normal order' })).toBeVisible();
  await page.screenshot({ path: '../.context/send-now/outbox-approved-send-now.png' });
  expect(consoleErrors).toEqual([]);
});

test('900 wide: the reply and the draft fit their pane, nothing is cut off on the right', async ({ page, consoleErrors }) => {
  await page.setViewportSize({ width: 900, height: 800 });
  // The pane is a grid; an auto column grew to its widest line and the pane clipped the rest (the reply text, the
  // reply buttons).
  const overflow = () =>
    page.evaluate(() => {
      const pane = document.getElementById('detail');
      if (!pane) return ['no pane'];
      const right = pane.getBoundingClientRect().right;
      return Array.from(pane.querySelectorAll('*'))
        .filter((e) => e.getBoundingClientRect().right > right + 1)
        .map((e) => `${e.tagName}.${String(e.className).slice(0, 60)} ${Math.round(e.getBoundingClientRect().right - right)}`)
        .slice(0, 5);
    });
  for (const touch of ['2001', '2004']) {
    await page.goto(`/outbox/${touch}`);
    await expect(page.getByRole('heading', { level: 2 })).toBeVisible();
    expect(await overflow(), `touch ${touch}`).toEqual([]);
  }
  expect(consoleErrors).toEqual([]);
});
