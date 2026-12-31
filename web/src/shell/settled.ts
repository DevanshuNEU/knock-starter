import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

// How long nothing may be loading before the page counts as settled. A view in its own chunk asks for its list only
// when React shows it, at least 300 ms after its skeleton, so a shorter quiet spell could fall in that gap.
export const SETTLE_QUIET_MS = 400;

/**
 * True once nothing has been loading for `SETTLE_QUIET_MS`: the page's own reads (its list, the sidebar, the first
 * email) have landed. It then stays true. The search index waits for this, so its read never competes with the page's.
 */
export function usePageSettled(): boolean {
  const queryClient = useQueryClient();
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (settled) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = () => {
      clearTimeout(timer);
      if (queryClient.isFetching() === 0) timer = setTimeout(() => setSettled(true), SETTLE_QUIET_MS);
    };
    const unsubscribe = queryClient.getQueryCache().subscribe(check);
    check();
    return () => {
      unsubscribe();
      clearTimeout(timer);
    };
  }, [queryClient, settled]);
  return settled;
}
