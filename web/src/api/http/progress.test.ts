import { progressMethods } from './progress';
import type { Transport } from './transport';
import type { ProgressView } from '../types';

const PERIOD = {
  label: 'This week', from: '2026-11-09', to: '2026-11-15', enough: false, quiet: false,
  stages: [
    { stage: 'requests' as const, label: 'Requests', count: 9, from: null },
    { stage: 'accepts' as const, label: 'Accepts', count: 3, from: { stage: 'requests' as const, count: 9 } },
  ],
  effort: [{ label: 'Requests sent', count: 9 }],
};
const PROGRESS: ProgressView = {
  asOf: '2026-11-10T15:14:00Z',
  today: { planned: 7, done: 2, requests: 2, applications: 0, accepted: 1, replied: 0 },
  week: PERIOD, month: { ...PERIOD, label: 'This month', from: '2026-11-01', to: '2026-11-30' },
  base: { since: '2026-11-03', requests: 9, accepts: 3, replies: 0, medianDaysToReply: null, enough: false, minRequests: 30 },
};

describe('progressMethods', () => {
  it('reads the view from its path and hands it back as it came', async () => {
    const get = vi.fn(async () => PROGRESS);
    const t = { get, send: vi.fn() } as unknown as Transport;
    expect(await progressMethods(t).progress!()).toEqual(PROGRESS);
    expect(get).toHaveBeenCalledWith('/api/progress', undefined);
  });
});
