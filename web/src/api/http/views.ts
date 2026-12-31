import type { OutreachClient } from '../client';

export type ViewName =
  | 'health'
  | 'shell'
  | 'search'
  | 'company'
  | 'plan'
  | 'outcomes'
  | 'progress'
  | 'today'
  | 'outbox'
  | 'sending'
  | 'needs-you'
  | 'no-go'
  | 'done'
  | 'posts';

export const ALL_VIEWS: readonly ViewName[] = [
  'health', 'shell', 'search', 'company', 'plan', 'outcomes', 'progress', 'today', 'outbox', 'sending', 'needs-you', 'no-go', 'done', 'posts',
];

/** Every method of the client and the view that serves it. A method added to the interface without a line here fails `pnpm typecheck`. */
export const VIEW_OF_METHOD: Record<Exclude<keyof OutreachClient, 'source'>, ViewName> = {
  health: 'health',
  shell: 'shell',
  pulse: 'shell',
  searchIndex: 'search',
  searchPostings: 'search',
  today: 'today',
  pick: 'today',
  unpick: 'today',
  backlog: 'today',
  removeCompany: 'today',
  restoreCompany: 'today',
  importedReplies: 'outbox',
  sortImport: 'outbox',
  outbox: 'outbox',
  outboxDetail: 'outbox',
  saveMessage: 'outbox',
  approve: 'outbox',
  approveAll: 'outbox',
  approveAllStatus: 'outbox',
  stopApproveAll: 'outbox',
  setPriority: 'outbox',
  unapprove: 'outbox',
  settleSend: 'outbox',
  skip: 'outbox',
  setReplyKind: 'outbox',
  compareDrafts: 'outbox',
  // The company writes belong to the company page's API (the Outbox uses them too).
  setRoleKind: 'company',
  pauseCompany: 'company',
  resumeCompany: 'company',
  releaseHold: 'company',
  closeCompany: 'company',
  reopenCompany: 'company',
  pauseSending: 'sending',
  resumeSending: 'sending',
  needsYou: 'needs-you',
  resolveReview: 'needs-you',
  reopenReview: 'needs-you',
  answerMoved: 'needs-you',
  // Set up job alerts (Dec 22): the boards and his ticks, on Needs you.
  jobAlerts: 'needs-you',
  markJobAlert: 'needs-you',
  noGo: 'no-go',
  liftNoGo: 'no-go',
  company: 'company',
  done: 'done',
  jobs: 'plan',
  jobsByHand: 'plan',
  passJob: 'plan',
  markApplied: 'plan',
  applied: 'plan',
  markReached: 'plan',
  clearReached: 'company',
  checkNow: 'plan',
  checkStatus: 'plan',
  // Interviewing (#349): the questions on Jobs and his answers.
  interviewQuestions: 'plan',
  answerInterview: 'plan',
  saveInterviewDetails: 'plan',
  // Sent outside Knock (#354): the question on Jobs and his answers.
  ownSent: 'plan',
  answerOwnSent: 'plan',
  saveNote: 'plan',
  confirmReason: 'plan',
  outcomePrompt: 'outcomes',
  logOutcome: 'outcomes',
  progress: 'progress',
  score: 'company',
  // Posts (#341): the list, his paste of an X link and his mark.
  posts: 'posts',
  clipPost: 'posts',
  markPost: 'posts',
};

/**
 * The views that have a method on the client. Only these can be sample data, so only these decide `source` (the
 * "Sample data" badge) and whether the fixture chunk loads: a view with no method on `OutreachClient` has nothing to be.
 */
export const SERVED_VIEWS: readonly ViewName[] = ALL_VIEWS.filter((v) => Object.values(VIEW_OF_METHOD).includes(v));

/** The views served by the API unless `?live=` or `VITE_LIVE_VIEWS` says otherwise. Each view's task adds its name. */
export const DEFAULT_LIVE_VIEWS: readonly ViewName[] = ['health', 'search', 'company', 'plan', 'outcomes', 'progress', 'needs-you', 'done', 'today', 'no-go', 'outbox', 'sending', 'shell', 'posts'];
