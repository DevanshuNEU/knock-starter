import { expect, test } from './fixtures';

// Today (2026-12-20, band-v2): Knock's main screen at /. One sentence answers the four questions, a strip counts them,
// and four cards hold the evidence. Every button goes to the page that does the work; none sends anything.
test('Today: the answer, the strip, the four cards, and each button goes to its page', async ({ page, consoleErrors }) => {
  await page.clock.install({ time: new Date('2026-11-10T15:14:00Z') });
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1, name: /^1 reply is waiting on you\./ })).toBeVisible();
  const sidebar = page.locator('[data-slot="sidebar"]');
  await expect(sidebar.getByRole('link', { name: /^Today/ })).toHaveAttribute('aria-current', 'page');

  // The strip: four counts, in question order, each jumping to its card.
  const strip = page.getByRole('navigation', { name: 'Today at a glance' });
  await expect(strip.getByRole('link')).toHaveText([/^1reply waiting/, /^0interviewing/, /drafts? to approve/, /^0job sources failing/]);
  // The sample's one-off rebuild is past its expected run, so the fourth card is Broken and names it.
  await expect(strip.getByRole('link').nth(3)).toHaveAttribute('href', '#broken');

  const cards = page.locator('section.area');
  await expect(cards.getByRole('heading', { level: 2 })).toHaveText(['Replies waiting on you', 'Apply today', 'Interview prep', 'Drafts waiting for you', 'Broken']);
  // Apply today: the sample's fitting jobs, big companies first; nothing here approves or sends.
  const apply = page.getByRole('region', { name: 'Apply today' });
  await expect(apply.getByText('0 of 5 today')).toBeVisible();
  await expect(apply.getByRole('button', { name: /^Copy resume prompt for / }).first()).toBeVisible();
  await expect(apply.getByRole('button', { name: /^Mark applied, / }).first()).toBeVisible();
  await expect(page.getByRole('region', { name: 'Broken' })).toContainText(/Rebuild\s*has not run since/);
  // Interview prep ends on one row: first calls by channel, all time, and this week's beside the channel that had one.
  const calls = page.getByRole('group', { name: 'First calls by channel' });
  await expect(calls).toContainText('5 in all, 1 this week');
  await expect(calls.getByRole('listitem')).toHaveText(['Inbound 1, 1 this week', 'Note or referral 1', 'Application 0', 'Cold email 0', 'Channel not recorded 3']);

  // Drafts: the Outbox's own check counts, and the review button opens a draft in the Outbox.
  const drafts = page.getByRole('region', { name: 'Drafts waiting for you' });
  await expect(drafts.getByText('pass every check')).toBeVisible();
  await expect(page.getByRole('button', { name: /^(Approve|Send|Skip|Pause)/ })).toHaveCount(0);
  await drafts.getByRole('link', { name: /^Review \d+ drafts?$/ }).click();
  await expect(page).toHaveURL(/\/outbox\/\d+$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Outbox' })).toBeVisible();

  // Back on Today, the reply opens in the Outbox with its thread selected.
  await page.goBack();
  await page.getByRole('link', { name: 'Open reply from Browserbase' }).click();
  await expect(page).toHaveURL(/\/outbox\/\d+$/);
  await expect(page.getByText('Browserbase is on hold')).toBeVisible();
  expect(consoleErrors).toEqual([]);
});

test('Today at 390: one column, the menu button, and every button 44 px tall', async ({ page, consoleErrors }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1, name: /waiting on you/ })).toBeVisible();
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
  for (const control of await page.locator('.today [data-slot="button"]').all()) {
    expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect(consoleErrors).toEqual([]);
});

// Today fills the content area at every width. From 1800 px the board has four equal tracks:
// one strip box per track, Replies under the first two, Drafts and Broken under one each, Apply today and Interview
// prep under all four. Below that the two columns stay, each strip box over its own column, and Apply today spans both.
// An Apply today row's fact starts on the text line of the strip's third count (the drafts count).
for (const width of [1440, 1920, 2560]) {
  test(`Today at ${width}: fills the width and the strip boxes sit over their card columns`, async ({ page, consoleErrors }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.goto('/');
    await expect(page.getByRole('heading', { level: 1, name: /waiting on you/ })).toBeVisible();
    // Apply today has its own read: wait for its rows before measuring them.
    await expect(page.locator('.today .apply').first()).toBeVisible();
    const m = await page.evaluate(() => {
      const edges = (el: Element) => {
        const b = el.getBoundingClientRect();
        return [Math.round(b.left), Math.round(b.right)];
      };
      const today = document.querySelector('.today')!;
      const card = (id: string) => edges(document.getElementById(id)!);
      const reply = document.querySelector('.today .reply time');
      return {
        today: edges(today),
        parent: edges(today.parentElement!),
        boxes: Array.from(document.querySelectorAll('.today .sbox')).map(edges),
        stages: Array.from(document.querySelectorAll('.today .stage')).map(edges),
        counts: Array.from(document.querySelectorAll('.today .stage .top')).map((el) => edges(el)[0]),
        replies: card('replies'),
        interviews: card('interviews'),
        drafts: card('drafts'),
        broken: card('broken'),
        time: reply ? edges(reply)[0] : null,
        apply: card('apply'),
        fact: edges(document.querySelector('.today .apply .why-row')!)[0],
        buttons: edges(document.querySelector('.today .apply .act')!)[1],
        rowRight: edges(document.querySelector('.today .apply')!)[1],
        scroll: document.documentElement.scrollWidth,
      };
    });
    expect(m.today).toEqual(m.parent);
    expect(m.scroll).toBeLessThanOrEqual(width);
    const [s0, s1, s2, s3] = m.stages as [number[], number[], number[], number[]];
    // Reply times start on the interviewing count's line, at every width.
    expect(m.time).toBe(m.counts[1]);
    // Apply today rows: the fact starts on the drafts count's line, the buttons end on the row's right line.
    expect(Math.abs(m.fact! - m.counts[2]!)).toBeLessThanOrEqual(1);
    expect(m.buttons).toBe(m.rowRight);
    if (width < 1800) {
      const [left, right] = m.boxes as [number[], number[]];
      expect([m.replies, m.interviews]).toEqual([left, left]);
      expect([m.drafts, m.broken]).toEqual([right, right]);
      expect(m.apply).toEqual([left[0], right[1]]);
    } else {
      expect(m.replies).toEqual([s0[0], s1[1]]);
      expect(m.drafts).toEqual(s2);
      expect(m.broken).toEqual(s3);
      expect(m.interviews).toEqual([s0[0], s3[1]]);
      expect(m.apply).toEqual([s0[0], s3[1]]);
      const widths = m.stages.map(([l, r]) => r! - l!);
      expect(Math.max(...widths) - Math.min(...widths)).toBeLessThanOrEqual(1);
    }
    expect(consoleErrors).toEqual([]);
  });
}
