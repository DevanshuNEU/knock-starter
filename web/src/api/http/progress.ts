import type { LiveMethods } from './client';
import { getJson } from './api';
import type { Transport } from './transport';

/** Progress (`GET /api/progress`): what he did and what came of it. The Jobs page's outreach line reads it. */
export const progressMethods = (t: Transport): LiveMethods => ({
  progress: () => getJson(t, '/api/progress'),
});
