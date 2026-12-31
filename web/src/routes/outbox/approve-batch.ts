import type { ApproveRun, Id, OutboxItem } from '@/api';
import { formatCount } from '@/lib/format';

type HasUnsaved = (messageId: Id) => boolean;

/** A draft he can still approve from the list: open, in Drafts to review. */
const isOpenDraft = (i: OutboxItem) => i.group === 'review' && i.state === 'drafted' && i.touchState === 'open';

/** An open draft with no block, no warning and no unsaved text: ticked when the dialog opens. */
export function cleanDrafts(items: OutboxItem[], hasUnsavedEdit: HasUnsaved): OutboxItem[] {
  return items.filter((i) => isOpenDraft(i) && i.blockCount === 0 && i.warnCount === 0 && !hasUnsavedEdit(i.messageId));
}

/**
 * Every draft the dialog may list: open, no block, no unsaved text. Clean drafts come first, then drafts with warnings,
 * each in list order. A warning never blocks an approve (#9), so he may tick them; the server still refuses a block.
 */
export function approvableDrafts(items: OutboxItem[], hasUnsavedEdit: HasUnsaved): OutboxItem[] {
  const ok = items.filter((i) => isOpenDraft(i) && i.blockCount === 0 && !hasUnsavedEdit(i.messageId));
  return [...ok.filter((i) => i.warnCount === 0), ...ok.filter((i) => i.warnCount > 0)];
}

export interface HeldBack {
  blocked: number;
  unsaved: number;
}

/** The open drafts the dialog leaves out, each counted once: a block first, then unsaved text. */
export function heldBack(items: OutboxItem[], hasUnsavedEdit: HasUnsaved): HeldBack {
  const held: HeldBack = { blocked: 0, unsaved: 0 };
  for (const i of items) {
    if (!isOpenDraft(i)) continue;
    if (i.blockCount > 0) held.blocked += 1;
    else if (hasUnsavedEdit(i.messageId)) held.unsaved += 1;
  }
  return held;
}

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

export function heldBackText(h: HeldBack): string | null {
  const parts = [h.blocked > 0 ? `${formatCount(h.blocked)} blocked` : null, h.unsaved > 0 ? `${formatCount(h.unsaved)} with unsaved edits` : null].filter(
    (p): p is string => p !== null,
  );
  if (parts.length === 0) return null;
  return `${parts.join(', ')} ${plural(h.blocked + h.unsaved, 'stays', 'stay')} here for you.`;
}

/** The bar's line under the count: how the drafts split. Null when none has a warning. */
export function splitText(clean: number, warned: number): string | null {
  if (warned === 0) return null;
  if (clean === 0) return warned === 1 ? 'It has a warning.' : `All ${formatCount(warned)} have warnings.`;
  return `${formatCount(clean)} clean, ${formatCount(warned)} with ${plural(warned, 'a warning', 'warnings')}.`;
}

/** "4 first emails and 7 follow-ups. No blocks, no warnings." A part with none is left out; warnings are named. */
export function batchSummary(drafts: OutboxItem[]): string {
  const followUps = drafts.filter((d) => d.seq > 0).length;
  const firsts = drafts.length - followUps;
  const warned = drafts.filter((d) => d.warnCount > 0).length;
  const parts = [
    firsts > 0 ? `${formatCount(firsts)} ${plural(firsts, 'first email', 'first emails')}` : null,
    followUps > 0 ? `${formatCount(followUps)} ${plural(followUps, 'follow-up', 'follow-ups')}` : null,
  ].filter((p): p is string => p !== null);
  const tail = warned === 0 ? 'No blocks, no warnings.' : `${formatCount(warned)} ${plural(warned, 'has a warning', 'have warnings')}. No blocks.`;
  return `${parts.join(' and ')}. ${tail}`;
}

/** The dialog's title; it follows the ticks. */
export const approveTitle = (n: number): string => (n === 0 ? 'Approve drafts' : `Approve ${formatCount(n)} ${plural(n, 'draft', 'drafts')}`);

/** The toast while his click can still be undone, and after: the server is only starting then. */
export const approvingText = (n: number): string => `Approving ${formatCount(n)} ${plural(n, 'draft', 'drafts')}.`;

/** The batch inside its undo window, before the server has it. */
export const waitingRun = (total: number): ApproveRun => ({ id: '', state: 'running', total, done: 0, approved: 0, refused: [], startedAt: '' });
export const isWaiting = (run: ApproveRun): boolean => run.id === '';

/** How a run stands, in one or two sentences. Every count of approved emails is the store's own. */
export function runText(run: ApproveRun): string {
  const some = `Approved ${formatCount(run.approved)} of ${formatCount(run.total)}`;
  switch (run.state) {
    case 'running':
      return some;
    case 'done':
      return run.approved === run.total ? `Approved ${formatCount(run.total)} ${plural(run.total, 'draft', 'drafts')}.` : `${some}.`;
    case 'stopped':
      return `Stopped. ${some}. The rest are still drafts.`;
    case 'interrupted':
      return `Knock restarted before it finished. ${some}. The rest are still drafts.`;
    case 'failed':
      return `Something went wrong. ${some}. The rest are still drafts. Review them and approve again.`;
  }
}

export const notApprovedText = (n: number): string => `${formatCount(n)} not approved`;
