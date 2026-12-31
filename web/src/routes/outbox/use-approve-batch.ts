import { useQueryClient } from '@tanstack/react-query';
import { queryKeys, usePageClient, type ApproveAllView, type IsoTime, type OutboxItem, type OutboxView } from '@/api';
import { useEdits } from '@/pending/edits';
import { usePendingWrite, type Patch, type PendingWrite } from '@/pending/pending';
import { approvingText, waitingRun } from './approve-batch';

/**
 * Approving a batch of drafts. Only here is `client.approveAll` called, and only after his click in the batch dialog.
 * One undoable write holds the whole batch: Undo or Z inside the window drops all of it. When the window ends one
 * request hands the drafts to the server, each at the revision the dialog showed. The server runs the #9 checks on
 * every draft, refuses any that changed, and goes on when the page closes. The rows stay in Drafts to review until the
 * store has them approved: nothing here says "approved" ahead of it.
 */
export function useApproveBatch(): (drafts: OutboxItem[]) => void {
  const client = usePageClient('outbox');
  const edits = useEdits();
  const write = usePendingWrite();
  const queryClient = useQueryClient();

  /** `seenAt`: when the list he ticked was read. A person whose address changed after it is refused by the server. */
  const build = (drafts: OutboxItem[], seenAt: IsoTime | undefined): PendingWrite => {
    const text = approvingText(drafts.length);
    // While the window runs the list knows a batch waits (no second one can start), and nothing else changes.
    const waiting: Patch<ApproveAllView> = { key: queryKeys.approveRun, apply: () => ({ run: waitingRun(drafts.length) }) };
    // The names a single approve uses, so Skip or Approve on one of these drafts takes just it out of the batch.
    const member = (d: OutboxItem) => `approve:${d.messageId}`;

    return {
      id: `approve-batch:${drafts.map((d) => d.messageId).join(',')}`,
      label: text,
      afterCommit: text,
      patches: [waiting],
      members: {
        ids: drafts.map(member),
        without: (id) => {
          const rest = drafts.filter((d) => member(d) !== id);
          return rest.length > 0 ? build(rest, seenAt) : null;
        },
      },
      commit: async (o) => {
        // Text he typed inside the window is not what he ticked: that draft stays with him.
        const ready = drafts.filter((d) => edits.get(d.messageId) === undefined);
        if (ready.length > 0) await client.approveAll(ready.map((d) => [d.messageId, d.revision]), o, seenAt);
      },
    };
  };

  return (drafts) => {
    if (drafts.length > 0) write(build(drafts, queryClient.getQueryData<OutboxView>(queryKeys.outbox)?.asOf));
  };
}
