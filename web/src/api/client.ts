import type { Id, IsoTime, Revision, CloseReason, RemoveReason, RoleKind, ReplyKind, PersonRef, ShellSummary, Pulse, SearchIndex, PostingHit, DailyEntry, TodayView, SendingStatus, Check, OutboxView, OutboxDetail, DraftCompare, NeedsYouView, ReviewFix, MovedAnswer, MovedAnswered, NoGoView, CompanyView, DoneView, HealthView, OutcomePromptView, ProgressView, ScoreView, NoteDraft, OutcomeKind, JobsParams, JobsView, ByHandView, PassJobResult, AppliedResult, AppliedView, DoneResult, ClearDoneResult, CheckNowResult, CheckStatus, InterviewQuestionsView, InterviewAnswered, InterviewDetails, OwnSentView, OwnSentAnswered, JobAlertsView, JobAlertMarked, SendPriority, ApproveAllView, PostsView, PostRow, PostStatus } from './types';

export interface WriteOptions { requestId: string; keepalive?: boolean } // keepalive: phase 2 uses fetch keepalive for flushes on pagehide
export type ApiErrorCode = 'blocked' | 'conflict' | 'capacity' | 'not_allowed' | 'not_found' | 'network';
export class ApiError extends Error { constructor(public code: ApiErrorCode, message: string, public checks: Check[] = []) { super(message) } }

export interface OutreachClient {
  readonly source: 'sample' | 'live';
  health(): Promise<HealthView>;
  shell(): Promise<ShellSummary>;
  pulse(): Promise<Pulse>; // one growing number; the shell polls it and refetches the plan, shell and Needs you when it moves
  searchIndex(): Promise<SearchIndex>;
  searchPostings(q: string): Promise<PostingHit[]>;

  today(): Promise<TodayView>;
  pick(companyId: Id, revision: Revision, o: WriteOptions): Promise<DailyEntry>;     // 'capacity' at the limit
  unpick(companyId: Id, revision: Revision, o: WriteOptions): Promise<DailyEntry>;
  backlog(companyId: Id, revision: Revision, o: WriteOptions): Promise<DailyEntry>;
  removeCompany(companyId: Id, reason: RemoveReason, note: string, revision: Revision, o: WriteOptions): Promise<void>;
  restoreCompany(companyId: Id, reason: string, revision: Revision, o: WriteOptions): Promise<void>; // removed to backlog

  importedReplies(): Promise<{ touchId: number; revision: number; company: string; contact: string; repliedAt: string }[]>;
  sortImport(id: Id, kind: 'clear' | Exclude<ReplyKind, 'unsorted'>, revision: Revision, o: WriteOptions): Promise<unknown>;
  outbox(): Promise<OutboxView>;
  outboxDetail(touchId: Id): Promise<OutboxDetail>;
  saveMessage(messageId: Id, edit: { subject: string; body: string; revision: Revision }, o: WriteOptions): Promise<OutboxDetail>;
  approve(messageId: Id, revision: Revision, o: WriteOptions, priority?: SendPriority, to?: string | null): Promise<OutboxDetail>; // 'blocked' with checks; priority: his Send next or Send now; to: the address the page showed
  approveAll(drafts: [messageId: Id, revision: Revision][], o: WriteOptions, seenAt?: IsoTime): Promise<ApproveAllView>; // answers at once: the server goes on by itself; 'not_allowed' while one runs; seenAt: when the list he ticked was read
  approveAllStatus(): Promise<ApproveAllView>;
  stopApproveAll(o: WriteOptions): Promise<ApproveAllView>; // what is approved stays approved
  setPriority(messageId: Id, priority: SendPriority, revision: Revision, o: WriteOptions): Promise<OutboxDetail>; // an approved email only; 'not_allowed' once claimed
  unapprove(messageId: Id, revision: Revision, o: WriteOptions): Promise<OutboxDetail>; // 'not_allowed' once claimed
  settleSend(messageId: Id, wentOut: boolean, revision: Revision, o: WriteOptions): Promise<OutboxDetail>; // an unclear send only (`OutboxDetail.settle` is 'ask'); false brings it back as a draft
  skip(messageId: Id, revision: Revision, o: WriteOptions): Promise<OutboxDetail>;      // 'not_allowed' in sending, send_unknown
  setReplyKind(touchId: Id, kind: Exclude<ReplyKind, 'unsorted'>, revision: Revision, o: WriteOptions): Promise<OutboxDetail>;
  setRoleKind(personId: Id, kind: RoleKind, revision: Revision, o: WriteOptions): Promise<PersonRef>;
  compareDrafts(messageId: Id, otherMessageId: Id): Promise<DraftCompare>;
  pauseCompany(companyId: Id, revision: Revision, o: WriteOptions): Promise<void>;
  resumeCompany(companyId: Id, revision: Revision, o: WriteOptions): Promise<{ released: number }>; // clears his pause only
  releaseHold(companyId: Id, revision: Revision, o: WriteOptions): Promise<{ released: number }>;   // a reply's hold, across the merged family
  closeCompany(companyId: Id, reason: CloseReason, note: string, revision: Revision, o: WriteOptions): Promise<void>;
  reopenCompany(companyId: Id, revision: Revision, o: WriteOptions): Promise<void>;
  pauseSending(o: WriteOptions): Promise<SendingStatus>;
  resumeSending(acknowledgeBlock: boolean, o: WriteOptions): Promise<SendingStatus>; // 'not_allowed' after a hard block without acknowledge

  needsYou(): Promise<NeedsYouView>;
  resolveReview(reviewId: Id, fix: ReviewFix, revision: Revision, o: WriteOptions): Promise<void>; // edit needs a source
  // Undo from Resolved, after the 8 second window: an ok, a no-go or a merge goes back open (a merge is unmerged). The revision is the
  // settled row's (`ResolvedReview.revision`). 'not_allowed' for a value he set (locked) or an item already open; 'conflict' when stale.
  reopenReview(reviewId: Id, revision: Revision, o: WriteOptions): Promise<void>;
  /** His answer to a job board that moved (Dec 22): a careers link, stopped hiring or closed, or not now. 'bad_request' names a link it cannot use. */
  answerMoved(reviewId: Id, answer: MovedAnswer, revision: Revision, o: WriteOptions): Promise<MovedAnswered>;
  /** Set up job alerts (Dec 22): the Workday boards Knock cannot read, for an email job alert on each. Reading writes nothing. */
  jobAlerts(): Promise<JobAlertsView>;
  /** His tick on one board ("alert set"), or taking it back. The first tick's time stands. 'not_found' for a board that is not Workday. */
  markJobAlert(boardId: Id, set: boolean, o: WriteOptions): Promise<JobAlertMarked>;

  noGo(): Promise<NoGoView>;
  liftNoGo(noGoId: Id, reason: string, o: WriteOptions): Promise<void>;

  company(companyId: Id): Promise<CompanyView>;
  done(): Promise<DoneView>;

  // Plan, outcomes and progress (#33)
  outcomePrompt(): Promise<OutcomePromptView>;
  progress(): Promise<ProgressView>;
  score(companyId: Id): Promise<ScoreView>; // 'not_found' for an unknown company

  logOutcome(touchId: Id, kind: OutcomeKind, revision: Revision, o: WriteOptions, replyKind?: Exclude<ReplyKind, 'unsorted' | 'auto_reply'>): Promise<{ revision: Revision }>;
  /** The job list (#156): one page of open postings, newest first; `after` is the cursor the last page sent. */
  jobs(params: JobsParams): Promise<JobsView>;
  /** Check by hand (2026-12-21): the big companies Knock cannot read politely right now, by name. Reading writes nothing. */
  jobsByHand(): Promise<ByHandView>;
  /** Pass hides one posting, never its company; the same request id answers the same. */
  passJob(postingId: Id, o: WriteOptions): Promise<PassJobResult>;
  /** Applied (#218): records that he applied online to the posting and takes it off the job list for good. Applied again writes nothing and says when. */
  markApplied(postingId: Id, o: WriteOptions): Promise<AppliedResult>;
  /** Every posting he applied to (#218), newest first. */
  applied(): Promise<AppliedView>;
  /** Done (#195): marks the posting's company as reached, even when he reached it outside Knock. Nothing else stops it; Done again on a marked company writes nothing. */
  markReached(postingId: Id, o: WriteOptions): Promise<DoneResult>;
  /** Takes his Done mark back (the company page's Undo). A company with no mark answers `cleared: false`. */
  clearReached(companyId: Id, o: WriteOptions): Promise<ClearDoneResult>;
  /** Check now (#194): records the request and starts the crawl job; a check already waiting or running is only reported. */
  checkNow(o: WriteOptions): Promise<CheckNowResult>;
  /** How the check is going (never cached): the page polls it every second while it is queued or running. */
  checkStatus(): Promise<CheckStatus>;
  /** Interviewing (#349): the questions the Jobs page asks, one per company with a mock interview folder. Reading writes nothing. */
  interviewQuestions(): Promise<InterviewQuestionsView>;
  /** His yes (`companyId`, one of the choices) closes that company as Interviewing, like his own close; his no (null) is remembered. 'not_allowed' when the question is gone. */
  answerInterview(folder: string, companyId: Id | null, o: WriteOptions): Promise<InterviewAnswered>;
  /** The round and next date after his yes, or his skip. 'not_allowed' after a no or once saved; 'not_allowed' for a bad date reads as the API's bad_request. */
  saveInterviewDetails(folder: string, details: InterviewDetails, o: WriteOptions): Promise<void>;
  /** Sent outside Knock (#354): the one grouped question about people he emailed by hand. Reading writes nothing. */
  ownSent(): Promise<OwnSentView>;
  /** His Add (`add` true: Knock knows them and never cold-emails them) or Dismiss (never asked again) for the groups `keys` names. 'not_allowed' when a group is gone or cannot be added. */
  answerOwnSent(keys: string[], add: boolean, o: WriteOptions): Promise<OwnSentAnswered>;
  saveNote(noteId: Id, edit: { text: string; reasonLine: string; revision: Revision }, o: WriteOptions): Promise<NoteDraft>;
  confirmReason(noteId: Id, revision: Revision, o: WriteOptions): Promise<NoteDraft>; // reasonState becomes 'confirmed'; 'not_allowed' with an empty line

  /** Posts (#341): founders' hiring posts of the last 30 days, fit and other, the ready X searches and DMtheFounder's last read. */
  posts(): Promise<PostsView>;
  /** His paste of one X post link: Knock reads that post and keeps it. A link it cannot use is 'blocked' with the line to show. The same post again answers its row. */
  clipPost(url: string, o: WriteOptions): Promise<PostRow>;
  /** His mark on a post: DM sent, emailed, skipped, or back to new (Undo). 'not_found' for an unknown post. */
  markPost(leadId: Id, status: PostStatus, o: WriteOptions): Promise<void>;
}
