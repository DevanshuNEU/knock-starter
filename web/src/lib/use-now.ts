import { useEffect, useState } from 'react';
import type { IsoTime } from '@/api';

const read = (): IsoTime => new Date().toISOString();

/**
 * The time now, read again every `everyMs` and when the tab is shown again, for a line that counts down to a moment.
 * Everything else counts from the answer's own `asOf`: an answer may be a minute or two old, which a countdown shows.
 */
export function useNow(everyMs = 15_000): IsoTime {
  const [now, setNow] = useState(read);
  useEffect(() => {
    const tick = () => setNow(read());
    const id = setInterval(tick, everyMs);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [everyMs]);
  return now;
}
