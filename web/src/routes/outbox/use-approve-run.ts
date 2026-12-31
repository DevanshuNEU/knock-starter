import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { pollMs, queryKeys, usePageClient, type ApproveRun } from '@/api';
import { useAnnounce } from '@/keyboard/hotkeys';
import { usePendingWrite, useViewQuery } from '@/pending/pending';
import { isWaiting, runText } from './approve-batch';

const RUN_POLL_MS = 1000;
const DISMISSED_KEY = 'outreach.outbox.approve-run-dismissed';

/**
 * The approve all run on the server: `run` is what the strip shows (null once he dismissed it), `busy` is true from his
 * click until it ends. When it ends the list and the sidebar read the store again.
 */
export function useApproveRun(): { run: ApproveRun | null; busy: boolean; stop: () => void; dismiss: () => void } {
  const client = usePageClient('outbox');
  const queryClient = useQueryClient();
  const write = usePendingWrite();
  const announce = useAnnounce();
  const status = useViewQuery(queryKeys.approveRun, () => client.approveAllStatus(), {
    pollMs: (v) => (v?.run?.state === 'running' ? RUN_POLL_MS : pollMs.outbox),
  });
  const run = status.data?.run ?? null;
  const busy = run?.state === 'running';
  const [dismissed, setDismissed] = useState(() => window.localStorage.getItem(DISMISSED_KEY));

  // The run he last saw end or found ended: the next one that ends is news.
  const last = useRef<{ id: string | undefined; busy: boolean }>({ id: run?.id, busy });
  useEffect(() => {
    const before = last.current;
    last.current = { id: run && !busy ? run.id : before.id, busy };
    if (!run || busy || !before.busy || run.id === before.id) return;
    void queryClient.invalidateQueries({ queryKey: queryKeys.outbox });
    void queryClient.invalidateQueries({ queryKey: queryKeys.shell, exact: true });
    announce(runText(run));
  }, [run, busy, queryClient, announce]);

  return {
    run: run && !isWaiting(run) && run.id !== dismissed ? run : null,
    busy,
    stop: () =>
      write({
        id: 'approve-all:stop',
        label: 'Stopping.',
        afterCommit: 'Stopping.',
        immediate: true,
        silent: true,
        patches: [{ key: queryKeys.approveRun, apply: (v) => v }],
        commit: (o) => client.stopApproveAll(o),
      }),
    dismiss: () => {
      if (!run) return;
      window.localStorage.setItem(DISMISSED_KEY, run.id);
      setDismissed(run.id);
    },
  };
}
