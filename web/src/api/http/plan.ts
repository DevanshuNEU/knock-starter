import type { LiveMethods } from './client';
import { getJson, sendJson } from './api';
import type { Transport } from './transport';

export const planMethods = (t: Transport): LiveMethods => ({
  jobs: (p) =>
    getJson(t, '/api/jobs', { query: { view: p.view, window: p.window, size: p.size, notContacted: p.notContacted ? 'true' : undefined, q: p.q || undefined, levels: p.levels?.length ? [...p.levels].sort().join(',') : undefined, h1b: p.h1b && p.h1b !== 'any' ? p.h1b : undefined, oneRowPerCompany: p.oneRowPerCompany ? 'true' : undefined, companyId: p.companyId, after: p.after || undefined, limit: p.limit } }),
  jobsByHand: () => getJson(t, '/api/jobs/by-hand'),
  passJob: (postingId, o) => sendJson(t, 'post', '/api/jobs/{posting_id}/pass', {}, o, { params: { posting_id: postingId } }),
  markApplied: (postingId, o) => sendJson(t, 'post', '/api/jobs/{posting_id}/applied', {}, o, { params: { posting_id: postingId } }),
  applied: () => getJson(t, '/api/applied'),
  markReached: (postingId, o) => sendJson(t, 'post', '/api/jobs/{posting_id}/done', {}, o, { params: { posting_id: postingId } }),
  checkNow: (o) => sendJson(t, 'post', '/api/jobs/check-now', {}, o),
  checkStatus: () => getJson(t, '/api/jobs/check'),
  interviewQuestions: () => getJson(t, '/api/interviews'),
  answerInterview: (folder, companyId, o) => sendJson(t, 'post', '/api/interviews/answer', { folder, companyId }, o),
  saveInterviewDetails: (folder, d, o) =>
    sendJson(t, 'post', '/api/interviews/details', { folder, round: d.round, nextOn: d.nextOn, skip: d.skip }, o).then(() => undefined),
  ownSent: () => getJson(t, '/api/own-sent'),
  answerOwnSent: (keys, add, o) => sendJson(t, 'post', '/api/own-sent/answer', { keys, add }, o),
  saveNote: (noteId, edit, o) =>
    sendJson(t, 'put', '/api/notes/{note_id}', edit, o, { params: { note_id: noteId } }),
  confirmReason: (noteId, revision, o) =>
    sendJson(t, 'post', '/api/notes/{note_id}/confirm', { revision }, o, { params: { note_id: noteId } }),
});
