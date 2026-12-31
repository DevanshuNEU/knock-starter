import type { LiveMethods } from './client';
import { getJson, sendJson } from './api';
import type { Transport } from './transport';

/**
 * Posts (#341): `GET /api/posts`, his paste of an X link (`POST /api/posts/clip`, a link Knock cannot use is a 422
 * `blocked` whose message is the line to show) and his mark (`POST /api/posts/{lead_id}/mark`, answers `{}`).
 */
export const postsMethods = (t: Transport): LiveMethods => ({
  posts: () => getJson(t, '/api/posts'),
  clipPost: (url, o) => sendJson(t, 'post', '/api/posts/clip', { url }, o),
  markPost: async (leadId, status, o) => {
    await sendJson(t, 'post', '/api/posts/{lead_id}/mark', { status }, o, { params: { lead_id: leadId } });
  },
});
