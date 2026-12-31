import type { ApproveRun, Id, OutboxItem } from '@/api';
import { buildFixture } from '@/api/fixture/data';
import { approvableDrafts, approveTitle, approvingText, batchSummary, cleanDrafts, heldBack, heldBackText, notApprovedText, runText, splitText } from './approve-batch';

const base = (): OutboxItem => {
  const found = buildFixture().outbox.items.find((i) => i.group === 'review' && i.state === 'drafted' && i.blockCount === 0 && i.warnCount === 0);
  if (!found) throw new Error('the fixture has no clean draft');
  return found;
};
let next = 9000;
const draft = (over: Partial<OutboxItem> = {}): OutboxItem => {
  next += 1;
  return { ...base(), touchId: next, messageId: next + 3000, seq: 0, ...over };
};
const none = () => false;

describe('cleanDrafts', () => {
  it('keeps a clean first email and a clean follow-up, in order', () => {
    const a = draft();
    const b = draft({ seq: 2 });
    expect(cleanDrafts([a, b], none)).toEqual([a, b]);
  });

  it.each<[string, Partial<OutboxItem>]>([
    ['a block', { blockCount: 1 }],
    ['a warning', { warnCount: 1 }],
    ['a closed thread', { touchState: 'closed' }],
    ['a paused company', { group: 'paused' }],
    ['an approved email', { state: 'approved', group: 'approved' }],
  ])('leaves out a draft with %s', (_, over) => {
    expect(cleanDrafts([draft(over)], none)).toEqual([]);
  });

  it('leaves out a draft with unsaved text', () => {
    const typed = draft();
    const other = draft();
    expect(cleanDrafts([typed, other], (id: Id) => id === typed.messageId)).toEqual([other]);
  });
});

describe('approvableDrafts', () => {
  it('keeps clean drafts first, then drafts with warnings, each in input order', () => {
    const warned1 = draft({ warnCount: 1 });
    const clean1 = draft();
    const warned2 = draft({ warnCount: 2 });
    const clean2 = draft({ seq: 3 });
    expect(approvableDrafts([warned1, clean1, warned2, clean2], none)).toEqual([clean1, clean2, warned1, warned2]);
  });

  it.each<[string, Partial<OutboxItem>]>([
    ['a block', { blockCount: 1 }],
    ['a block and a warning', { blockCount: 1, warnCount: 1 }],
    ['a closed thread', { touchState: 'closed' }],
    ['a paused company', { group: 'paused' }],
    ['an approved email', { state: 'approved', group: 'approved' }],
  ])('leaves out a draft with %s', (_, over) => {
    expect(approvableDrafts([draft(over)], none)).toEqual([]);
  });

  it('leaves out a draft with unsaved text, warned or not', () => {
    const typed = draft({ warnCount: 1 });
    const other = draft({ warnCount: 1 });
    expect(approvableDrafts([typed, other], (id: Id) => id === typed.messageId)).toEqual([other]);
  });
});

describe('heldBack', () => {
  it('counts a draft once: a block first, then unsaved text. A warning is not held back', () => {
    const items = [draft({ blockCount: 1, warnCount: 1 }), draft({ warnCount: 2 }), draft(), draft()];
    const typed = items[3]!.messageId;
    expect(heldBack(items, (id) => id === typed)).toEqual({ blocked: 1, unsaved: 1 });
  });

  it('ignores rows that are not open drafts in review', () => {
    expect(heldBack([draft({ group: 'sent', state: 'sent' }), draft({ group: 'paused', blockCount: 1 })], none)).toEqual({ blocked: 0, unsaved: 0 });
  });
});

describe('copy', () => {
  it('heldBackText says what stays and reads right in the singular', () => {
    expect(heldBackText({ blocked: 2, unsaved: 1 })).toBe('2 blocked, 1 with unsaved edits stay here for you.');
    expect(heldBackText({ blocked: 1, unsaved: 0 })).toBe('1 blocked stays here for you.');
    expect(heldBackText({ blocked: 0, unsaved: 0 })).toBeNull();
  });

  it('batchSummary counts first emails and follow-ups and drops a zero part', () => {
    const mixed = [...Array.from({ length: 4 }, () => draft()), ...Array.from({ length: 7 }, () => draft({ seq: 2 }))];
    expect(batchSummary(mixed)).toBe('4 first emails and 7 follow-ups. No blocks, no warnings.');
    expect(batchSummary([draft({ seq: 1 })])).toBe('1 follow-up. No blocks, no warnings.');
    expect(batchSummary([draft()])).toBe('1 first email. No blocks, no warnings.');
  });

  it('splitText says how many are clean and how many have warnings', () => {
    expect(splitText(3, 11)).toBe('3 clean, 11 with warnings.');
    expect(splitText(3, 1)).toBe('3 clean, 1 with a warning.');
    expect(splitText(0, 14)).toBe('All 14 have warnings.');
    expect(splitText(0, 1)).toBe('It has a warning.');
    expect(splitText(5, 0)).toBeNull();
  });

  it('batchSummary names how many ticked drafts have warnings', () => {
    expect(batchSummary([draft(), draft({ warnCount: 1 }), draft({ seq: 2, warnCount: 2 })])).toBe('2 first emails and 1 follow-up. 2 have warnings. No blocks.');
    expect(batchSummary([draft({ warnCount: 1 })])).toBe('1 first email. 1 has a warning. No blocks.');
  });

  it('approveTitle follows the count', () => {
    expect(approveTitle(11)).toBe('Approve 11 drafts');
    expect(approveTitle(1)).toBe('Approve 1 draft');
    expect(approveTitle(0)).toBe('Approve drafts');
  });

  it('approvingText never says approved, is singular for one and marks thousands', () => {
    expect(approvingText(1)).toBe('Approving 1 draft.');
    expect(approvingText(4954)).toBe('Approving 4,954 drafts.');
    expect(approveTitle(4954)).toBe('Approve 4,954 drafts');
  });

  it('runText counts what the store has while it runs, and says how it ended', () => {
    const run = (r: Partial<ApproveRun>): ApproveRun => ({ id: 'r', state: 'running', total: 4954, done: 1203, approved: 1200, refused: [], startedAt: '', ...r });
    expect(runText(run({}))).toBe('Approved 1,200 of 4,954');
    expect(runText(run({ state: 'done', done: 4954, approved: 4954 }))).toBe('Approved 4,954 drafts.');
    expect(runText(run({ state: 'done', total: 1, approved: 1 }))).toBe('Approved 1 draft.');
    expect(runText(run({ state: 'done', done: 4954, approved: 4950 }))).toBe('Approved 4,950 of 4,954.');
    expect(runText(run({ state: 'stopped' }))).toBe('Stopped. Approved 1,200 of 4,954. The rest are still drafts.');
    expect(runText(run({ state: 'interrupted' }))).toBe('Knock restarted before it finished. Approved 1,200 of 4,954. The rest are still drafts.');
    expect(runText(run({ state: 'failed' }))).toContain('Approved 1,200 of 4,954. The rest are still drafts.');
    expect(notApprovedText(4)).toBe('4 not approved');
  });
});
