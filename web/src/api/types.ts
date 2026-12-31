export type Id = number;
export type IsoTime = string;   // UTC, "2026-11-10T15:14:00Z"
export type IsoDate = string;   // a calendar date, "2026-11-10"; never pass it to new Date()
export type Revision = number;

export type CompanyStatus = 'candidate' | 'backlog' | 'working' | 'closed' | 'removed';
export type CloseReason = 'referral' | 'interview' | 'no_sponsorship' | 'no_referrals' | 'already_hired' | 'not_now' | 'other';
export type RemoveReason = 'not_a_fit' | 'already_in_touch' | 'bigger_than_it_looks' | 'other'; // stored as company.remove_reason text
export type RoleKind = 'engineer' | 'manager' | 'founder' | 'recruiter' | 'alum' | 'other';
export type LevelTier = 'new_grad' | 'early_career' | 'swe1' | 'swe2' | 'open' | 'not_stated' | 'senior';
export type Confidence = 'confirmed' | 'estimate' | 'guess';
export type FactKind = 'size' | 'stage' | 'sponsorship' | 'domain' | 'hq' | 'everify' | 'lca' | 'cap_exempt' | 'staffing_risk' | 'funding' | 'headcount';
export type SourceKind =
  | 'hand' | 'posting' | 'old_dashboard' | 'yc' | 'builtin' | 'linkedin' | 'website' | 'formd' | 'lca' | 'everify' | 'other'
  | 'stapply' | 'commoncrawl' | 'hn' | 'simplify';
export type SponsorshipShown = 'has_sponsored' | 'says_yes' | 'says_no' | 'opt_only' | 'unclear' | 'not_stated'; // derived
export type MessageState = 'planned' | 'drafted' | 'approved' | 'sending' | 'send_unknown' | 'sent' | 'failed' | 'skipped';
export type TouchState = 'open' | 'replied' | 'bounced' | 'closed';
export type ReplyKind = 'unsorted' | 'interested' | 'not_now' | 'said_no' | 'asked_to_stop' | 'auto_reply';
export type OutboxGroup = 'replied' | 'review' | 'approved' | 'sending' | 'checking' | 'sent' | 'paused' | 'closed'; // derived
export type CheckSeverity = 'block' | 'warn' | 'pass';
export type ReviewKind =
  | 'board_unreadable' | 'board_empty' | 'sponsorship_unclear' | 'size_unknown' | 'size_guess' | 'domain_missing' | 'flagged'
  | 'merge_candidate' | 'reader_disagrees' | 'careers_changed' | 'size_check' | 'board_moved';
export type NoGoReason = 'no_sponsorship' | 'citizenship' | 'over_300' | 'defence_contractor' | 'agency' | 'said_no' | 'stop_reply' | 'not_a_fit' | 'other';
export type NoGoSource = 'owner' | 'rules' | 'reply' | 'import' | 'claude';
// Who wrote a no-go row, in the page's words: `rules` rows were written by the ranker (it stopped in #154).
export type NoGoWrittenBy = 'you' | 'ranker' | 'reply' | 'import' | 'claude';
export type Actor = 'owner' | 'claude' | 'sender' | 'crawler' | 'rules' | 'daily_list' | 'import' | 'system' | 'source' | 'reader';
export type ImportSource = 'data_js' | 'local_storage' | 'contacts_json' | 'radar_db' | 'devboard' | 'contacted_txt' | 'company_notes';
export type JobKind =
  | 'install' | 'rebuild' | 'crawl' | 'daily_list' | 'sender' | 'import' | 'discover' | 'resolve' | 'find_boards'
  | 'read_boards' | 'watch_pages' | 'read_postings' | 'rank' | 'plan' | 'prepare';
export type ReadResult = 'ok' | 'empty' | 'error';
export type SenderState = 'running' | 'paused_by_you' | 'paused_hard_block' | 'outside_window' | 'weekend' | 'signed_out'; // derived from sender.pause_kind and the clock
export type SavedBy = 'claude' | 'owner' | 'sender' | 'import';

export interface PersonRef { id: Id; name: string; title: string; roleKind: RoleKind; email: string | null; linkedinUrl: string | null; revision: Revision }
// The newest reply holding the company, on any channel (a LinkedIn reply holds as an email reply does, #9).
export interface HoldingReply { channel: Channel; person: PersonRef | null; at: IsoTime }
// `held` is the sender's hold, whatever the reply's channel; `heldByTouchId` is the email touch holding it, if one does.
export interface CompanyRef {
  id: Id; name: string; status: CompanyStatus; pausedAt: IsoTime | null; heldByTouchId: Id | null; held: boolean;
  heldByReply: HoldingReply | null;
}
export interface Fact {
  id: Id; fact: FactKind; value: string; low: number | null; high: number | null; confidence: Confidence;
  locked: boolean; sourceKind: SourceKind; sourceRef: string; quote: string; observedOn: IsoDate | null;
}
export interface RoleToName {
  postingId: Id; title: string; url: string; location: string; firstSeenAt: IsoTime;
  levelTier: LevelTier; yearsAsked: number | null; start2027: boolean;
}
export interface JobRunSummary {
  job: JobKind; startedAt: IsoTime; finishedAt: IsoTime | null; status: 'running' | 'ok' | 'partial' | 'failed';
  error: string; counts: { label: string; value: number }[]; // from job_run.summary
  expectedNextAt: IsoTime | null; late: boolean;             // derived
}

// Health (#11 Task 6)
export interface ReadQueueStatus {
  queued: number; leased: number; leaseExpired: number; done: number; refused: number;
  oldestQueuedAgeHours: number | null; lastNight: JobRunSummary | null;
}
export interface HealthView {
  asOf: IsoTime;
  store: { version: number; rulesetVersion: string | null };
  jobs: JobRunSummary[]; readQueue: ReadQueueStatus;
  boards: { active: number; dueNow: number; erroring: number };
  watchedPages: { total: number; changedLast7Days: number };
  sender: { state: SenderState; sentToday: number; limitToday: number };
}

// Shell (spec 13.1)
/** `GET /api/pulse`: the newest event id. It only grows; a change means something was written (the MCP bridge too). */
export interface Pulse { revision: number }
/** The sidebar's scorecard line (#153): `text` from the newest card, `alarms` the texts of the alarms that hold, `tone` bad when any. */
export interface PipelineLine { text: string; alarms: string[]; tone: 'bad' | 'idle' }
export interface ShellSummary {
  asOf: IsoTime; unhandledReplies: number; draftsToReview: number;
  openReviewItems: number; noGoCount: number; doneCount: number; appliedCount: number;
  sending: { state: SenderState; sentToday: number; limitToday: number };
  repliesThisMonth: number; jobs: JobRunSummary[];
  pipeline: PipelineLine | null; // the scorecard line; null when the store could not be read for it
}
export interface SearchCompany { id: Id; name: string; aliases: string[]; domain: string | null; status: CompanyStatus; statusLine: string; inProgress: boolean }
export interface SearchPerson { id: Id; companyId: Id; companyName: string; name: string; title: string; email: string | null; statusLine: string }
export type CompanyHit = SearchCompany; // GET /api/search/companies: the same row the index carries
export interface SearchIndex { asOf: IsoTime; companies: SearchCompany[]; people: SearchPerson[] }
export interface PostingHit { postingId: Id; title: string; companyId: Id; companyName: string; open: boolean }

// Today (spec 13.2)
export interface DailyEntry {
  company: CompanyRef & { domain: string | null; hq: string };
  listGroup: ListGroup; rank: number; state: 'proposed' | 'picked' | 'backlog' | 'removed'; revision: Revision;
  role: RoleToName | null; size: Fact | null; stage: Fact | null; sponsorship: SponsorshipShown;
  sponsorshipFact: Fact | null; domainFact: Fact | null; mailServerOk: boolean | null; // needs #4 0002 (stored MX check)
  why: string; otherRoles: { title: string; firstSeenAt: IsoTime }[]; peopleCount: number; draftCount: number;
  firstProposedOn: IsoDate;
}
export interface StillEmailing {
  company: CompanyRef; day: number; days: number; emailed: number; budget: number;
  nextStep: { kind: 'review_drafts' | 'fix_review' | 'answer_reply' | 'nothing' | 'paused'; text: string };
  state: 'emailing' | 'held' | 'paused' | 'waiting';
}
export interface TodayView {
  asOf: IsoTime; date: IsoDate; builtAt: IsoTime | null; capacity: number; picked: number;
  notReady: { reason: 'weekend' | 'not_built' | 'job_failed'; text: string } | null; // derived, so the browser never decides from its clock
  proposed: DailyEntry[]; backlog: DailyEntry[]; stillEmailing: StillEmailing[]; listJob: JobRunSummary | null;
}

// Outbox (spec 13.4)
// What one sender account does today (outreach.sending.status.ACCOUNT_STATES).
export type AccountState = 'sending' | 'paused_by_you' | 'paused_hard_block' | 'signed_out' | 'reading_only' | 'not_sending_yet';
export type AuthState = 'unknown' | 'ok' | 'signed_out' | 'wrong_account' | 'app_closed';
// One account on the strip: its line is the address, then `text` ("4 of 15 today", "reading replies only").
export interface AccountStatus {
  address: string; lane: 'sponsor' | 'general' | null; sends: boolean; state: AccountState; text: string;
  paused: boolean; pauseReason: string; authState: AuthState; sentToday: number; limit: number;
}
export interface SendingStatus {
  state: SenderState; pausedReason: string; pausedAt: IsoTime | null; gmailMessage: string | null;
  sentToday: number; limitToday: number; rampLevel: number; rampLevels: number[]; nextLimitIfClean: number; // sums over the sending accounts; the ramp is the lead account's
  lastStepDown: { at: IsoTime; reason: string } | null;
  signals: { bounceRate3d: number; gmailErrorsToday: number; stopRepliesToday: number };
  window: { start: string; end: string };
  nextSend: { at: IsoTime; tz: string; touchId: Id; personName: string; companyName: string } | null;
  noneReason: string | null; revision: Revision;
  accounts: AccountStatus[]; // every account, in config order
}
export type CheckFix =
  | { kind: 'compare'; otherMessageId: Id } | { kind: 'review_item'; reviewId: Id }
  | { kind: 'no_go'; noGoId: Id } | { kind: 'role_kind' };
export interface Check {
  code: string; severity: CheckSeverity; title: string; detail: string; fix: CheckFix | null;
  spans: { field: 'subject' | 'body'; start: number; end: number }[];
}
// The sender's own reason an approved email waits, goes now (`ready`) or never goes (a stop): the queue's REASONS.
export type ScheduleReason =
  | 'ready' | 'sender_paused' | 'signed_out' | 'old_sender_running' | 'message_id_unproven' | 'not_business_day'
  | 'daily_limit' | 'spacing' | 'window' | 'bad_timezone' | 'followup_not_due' | 'earlier_followup' | 'company_paused' | 'company_held'
  | 'per_company_limit' | 'per_company_gap' | 'no_address' | 'no_thread' | 'lane_waits' | 'inbound_unread'
  | 'firsts_first'
  | 'company_closed' | 'no_go' | 'reply_stop' | 'touch_done';
export interface Schedule { // derived: the sender's verdict for an approved email (a draft has none)
  earliestAt: IsoTime | null; projectedAt: IsoTime | null; projectedDay: IsoDate | null; projectedClock: string | null; // the sender's estimate, and its New York day
  laterThan: IsoDate | null; // set for one that goes after the days with times (thousands can be approved): the last such day
  tz: string; reason: ScheduleReason;
  text: string; companySentToday: number; companySlotsLeft: number;
}
/** His Send next (first in its account's queue, every rule kept) or Send now (the sender's next run, outside the
 * normal hours too, every stop kept; one that could not go that New York day reads as Send next). Only an approved
 * email has one other than normal (#281). */
export type SendPriority = 'normal' | 'next' | 'now';
/** A company's H-1B tag from the H-1B list (#252): a plain fact, never a sort or a hide. `detail` is the hover text. */
export interface H1bTag { label: string; detail: string; trend: string }
export interface OutboxItem {
  touchId: Id; messageId: Id; seq: 0 | 1 | 2 | 3 | 4; state: MessageState; touchState: TouchState;
  group: OutboxGroup; sortKey: string; person: PersonRef; company: CompanyRef;
  subject: string; preview: string; summary: string; worst: CheckSeverity | null; blockCount: number; warnCount: number;
  at: IsoTime; schedule: Schedule | null; nextDue: { seq: 1 | 2 | 3 | 4; on: IsoDate } | null; revision: Revision;
  priority: SendPriority;
  h1b: H1bTag | null; /* the company's H-1B tag; null: no H-1B list built (#252) */
}
export interface OutboxCounts { replied: number; review: number; approved: number; sending: number; checking: number; sent: number; paused: number; closed: number }
export interface OutboxView {
  asOf: IsoTime; sending: SendingStatus; items: OutboxItem[]; counts: OutboxCounts;
  closedBreakdown: { bounced: number; skipped: number; companyClosed: number; noGo: number };
}
/** Approve all (#9, Dec 28): one run on the server for his one click. `approved` is what the store has, never a guess. */
export interface ApproveRefusal { messageId: Id; touchId: Id | null; personName: string; companyName: string; reason: string }
export interface ApproveRun {
  id: string; state: 'running' | 'done' | 'stopped' | 'interrupted' | 'failed'; // interrupted: Knock restarted halfway
  total: number; done: number; approved: number; refused: ApproveRefusal[]; startedAt: IsoTime;
}
export interface ApproveAllView { run: ApproveRun | null }
export interface ThreadMessage { seq: 0 | 1 | 2 | 3 | 4 | null; direction: 'out' | 'in'; subject: string; body: string; at: IsoTime; from: string } // in: inbound_message
export interface OutboxDetail {
  asOf: IsoTime; item: OutboxItem; body: string; hook: { text: string; on: IsoDate | null }; project: string; role: RoleToName | null;
  checks: Check[]; savedBy: SavedBy; savedAt: IsoTime;
  followups: { seq: 1 | 2 | 3 | 4; dueOn: IsoDate; sentAt: IsoTime | null; state: MessageState }[];
  firstSentAt: IsoTime | null; gmailThreadUrl: string | null; // derived from touch.gmail_thread_id, in the touch's own Gmail account
  fromAccount: { address: string | null; text: string }; // the touch's account, or the one the sender would pick, or what it waits for
  reply: { from: string; at: IsoTime; text: string; kind: ReplyKind } | null; touchRevision: Revision;
  held: { touchId: Id; personName: string; state: MessageState; seq: 0 | 1 | 2 | 3 | 4; dueOn: IsoDate | null }[];
  thread: ThreadMessage[]; bounceReason: string | null;
  settle: 'ask' | 'recording' | null; // an email Knock is not sure it sent: his to answer, or his "it went out" not recorded yet
}
export interface DraftCompare {
  a: { messageId: Id; personName: string; body: string }; b: { messageId: Id; personName: string; body: string };
  similarity: number; matches: { aStart: number; aEnd: number; bStart: number; bEnd: number }[];
}

// Needs you (spec 13.5)
export interface ReviewItem {
  id: Id; kind: ReviewKind; company: CompanyRef & { picked: boolean }; holdsEmail: boolean; reason: string;
  needsHim: boolean; // holds up an email, he flagged it, or Claude's no-go suggestion: red and counted; else a note
  openedAt: IsoTime; ageDays: number; reopened: { previous: string; changed: string } | null;
  quote: { text: string; postingId: Id; postingTitle: string; url: string; firstSeenAt: IsoTime } | null;
  reads: { at: IsoTime; result: ReadResult; detail: string }[]; lastOkAt: IsoTime | null; openPostings: number | null;
  sizeFacts: Fact[]; revision: Revision;
  inPlay: boolean; // being worked, picked or planned: Needs you lists these first and the rest under Later (#11 Task 20)
  merge: MergeCompare | null; // a merge question's two sides (#16); null for every other kind
  moved: MovedBoard | null; // a job board that moved (Dec 22); null for every other kind
}
// A job board that moved (outreach.review.moved): the company's board addresses that are gone, what they cost, where to look.
export interface MovedBoardAddress {
  boardId: Id; system: string; token: string; address: string | null; error: string; outSince: IsoTime;
  found: string | null; // what a check by hand found, newest
}
export interface MovedBoard { boards: MovedBoardAddress[]; fittingPerMonth: number; site: string | null; search: string }
// A careers link he gave a moved board this week, and what Knock made of it (`state`, then the counts once read).
export interface BoardGiven {
  reviewId: Id; company: string; companyId: Id; at: IsoTime; result: 'board' | 'watched' | 'merge'; system: string | null; token: string | null; url: string;
  state: 'waiting' | 'read' | 'failed' | 'watched' | 'no_reader' | 'merge'; openJobs: number | null; fitting: number | null;
}
export type MovedAnswer = { answer: 'link'; url: string } | { answer: 'stopped'; said: string } | { answer: 'not_now' };
export interface MovedAnswered {
  id: Id; revision: Revision; result: 'board' | 'watched' | 'merge' | 'stopped' | 'not_now'; note: string; given: BoardGiven | null; backOn: IsoTime | null;
}
// One side of a merge question, as outreach.review.merge reads it (#16). `boards` are "<ats>:<token>".
export interface MergeSide {
  companyId: Id; name: string; domain: string | null; size: string | null; stage: string | null; aliases: string[];
  boards: string[]; openPostings: number; people: number; touches: number; status: CompanyStatus;
}
// `a` is the item's company, `b` the one its key names; `warning` is said on the confirm for a tie company.
export interface MergeCompare { a: MergeSide; b: MergeSide; why: string; suggestedKeep: 'a' | 'b'; warning: string | null }
export interface ResolvedReview {
  id: Id; kind: ReviewKind; companyName: string; resolution: 'marked_ok' | 'marked_no_go' | 'field_edited'; note: string; at: IsoTime; locked: boolean;
  revision: Revision; canUndo: boolean; // canUndo: a reopen would take it back (ok, no-go or a merge)
}
// `open` is Needs you: only companies he is working (in play, emailed or holding a reply, #9). `dataGaps` is every other
// open item, by the company's rank: never in the badge, nothing there holds up an email.
export interface NeedsYouView {
  asOf: IsoTime; open: ReviewItem[]; dataGaps: ReviewItem[]; resolvedThisWeek: ResolvedReview[]; boardsJob: JobRunSummary | null; settledToday: number;
  boardsGiven: BoardGiven[]; // careers links he gave a job board that moved this week, newest first
}
export type ReviewFix =
  | { kind: 'ok' }
  | { kind: 'edit'; field: 'domain' | 'size' | 'sponsorship' | 'board_url'; value: string; source: string }
  | { kind: 'no_go'; reason: NoGoReason; source: string }
  | { kind: 'merge'; keep: 'a' | 'b' }; // only for merge_candidate: a is the item's company, b the other one (#11 Task 20)

// No-go (spec 13.6). Two kinds of row: a no_go table row (liftable), or a removed company (restorable).
export interface NoGoRow {
  kind: 'no_go'; noGoId: Id;
  target: { kind: 'company'; company: CompanyRef } | { kind: 'person'; person: PersonRef; companyName: string };
  reason: NoGoReason; quote: string; note: string; source: NoGoSource; writtenBy: NoGoWrittenBy; sourceRef: string;
  sourceUrl: string | null; importSource: ImportSource | null; // derived from source_ref
  addedAt: IsoTime;
}
export interface RemovedRow { kind: 'removed'; company: CompanyRef & { revision: Revision }; removeReason: string; note: string; removedAt: IsoTime }
// A company the ranker hides, with the reason it stored. provisional: "hidden, pending reader".
// tiny (2026-12-21): 10 or fewer people on record; over_size stays only for rows written before size stopped hiding.
export type HideKind = 'no_go' | 'tiny' | 'over_size' | 'no_sponsorship';
export interface HiddenCompany { company: CompanyRef; kind: HideKind; reason: string; provisional: boolean }
export interface NoGoView {
  asOf: IsoTime; companies: (NoGoRow | RemovedRow)[]; people: NoGoRow[];
  countsByReason: { reason: NoGoReason | 'removed'; count: number }[];
  hiddenCompanies: HiddenCompany[];
}

// Company (spec 13.7)
export interface PostingFlag { field: string; readerValue: string | null; rulesValue: string | null; readerQuote: string; rulesQuote: string }
export interface PostingRow {
  id: Id; title: string; location: string; url: string; firstSeenAt: IsoTime; lastSeenAt: IsoTime;
  closedAt: IsoTime | null; closeReason: string | null; levelTier: LevelTier;
  sponsorship: 'yes' | 'no' | 'opt_only' | 'unclear' | 'silent'; state: 'open' | 'closed' | 'out_of_lane' | 'hidden'; hiddenRule: string | null;
  flags: PostingFlag[]; // fields where the reader and the rules disagree, with both quotes ([] when the reader has not read it)
}
export interface CompanyPerson { person: PersonRef; channel: 'email' | 'linkedin'; statusLine: string; tone: 'ok' | 'info' | 'warn' | 'bad' | 'idle'; lastTouchAt: IsoTime | null }
export interface CompanyEvent { id: Id; at: IsoTime; kind: string; text: string; actor: Actor; importSource: ImportSource | null }
export interface CompanyView {
  asOf: IsoTime;
  company: CompanyRef & { domain: string | null; aliases: string[]; hq: string; pickedOn: IsoDate | null; day: number | null;
    closed: { reason: CloseReason; note: string; at: IsoTime } | null; revision: Revision };
  summary: string; facts: Fact[]; sponsorshipShown: SponsorshipShown; mailServerOk: boolean | null;
  board: { ats: string; token: string; url: string; lastRead: ReadResult | null; lastReadAt: IsoTime | null; errorStreak: number; emptyStreak: number } | null;
  role: RoleToName | null; postings: PostingRow[]; people: CompanyPerson[];
  touches: { touchId: Id; person: PersonRef; state: TouchState; summary: string; messages: ThreadMessage[] }[];
  evidence: Fact[]; events: CompanyEvent[]; reviewItems: ReviewItem[]; rulesetVersion: string;
}

// Score breakdown (#6, #11): what the ranker stored for a company, read as stored and never recomputed.
// share = points / the sum of |points|, signed (0 when every signal is neutral); rank is null for a hidden company.
export type RankConfidence = 'high' | 'medium' | 'low';
export interface ScoreSignal {
  name: string; label: string; value: number; weight: number; points: number; share: number; neutral: boolean;
  reason: string; confidence: RankConfidence; basis: string; source: SourceLink | null;
}
export interface ScoreView {
  asOf: IsoTime; companyId: Id; rankerVersion: string; score: number; rank: number | null; ofCompanies: number;
  lanes: { lane: 'level_role' | 'intern_junior' | 'any_us_role'; strongest: boolean }[]; signals: ScoreSignal[];
  rankReason: string; confidence: { level: RankConfidence; basis: string }; scoredAt: IsoTime;
  previous: { rankerVersion: string; score: number } | null;
}

// Watch list (#33): changed careers pages, new companies with a reason and no role, possible duplicates
export type WatchKind = 'careers_changed' | 'new_reason_no_role' | 'merge_candidate';
export interface SourceLink { label: string; url: string }
export interface WatchItem { id: Id; kind: WatchKind; company: CompanyRef; text: string; at: IsoTime; link: SourceLink | null; reviewId: Id | null }
export interface WatchView { asOf: IsoTime; items: WatchItem[] }

// Outcomes (#33 seam, #11 Task 12): the prompt, a touch's history. person is null for an application (no person).
export type Channel = 'linkedin_request' | 'linkedin_message' | 'email' | 'application' | 'hn_reply' | 'other';
export type OutcomeKind = 'accepted' | 'replied' | 'referred' | 'interview' | 'offer' | 'quiet';
export interface PromptTouch { touchId: Id; person: PersonRef | null; company: CompanyRef; channel: Channel; sentAt: IsoTime; ageDays: number; context: string; revision: Revision }
export interface OutcomePromptView { asOf: IsoTime; touches: PromptTouch[] }
export interface TouchHistory {
  touchId: Id; channel: Channel; person: PersonRef | null; company: CompanyRef; sentAt: IsoTime;
  accepted: IsoTime | null; replied: IsoTime | null; replyKind: Exclude<ReplyKind, 'auto_reply'> | null;
  referred: IsoTime | null; interview: IsoTime | null; offer: IsoTime | null; quiet: IsoTime | null;
  events: CompanyEvent[]; revision: Revision;                                                  // events newest first
}

// Progress (#33 seam, #11 Task 13). A funnel row is a count with its denominator, never a rate:
// accepts and replies of every channel are counted against linkedin_request requests, so only BaseRates is a rate.
export type FunnelKey = 'requests' | 'accepts' | 'replies' | 'referrals' | 'interviews';
export interface FunnelStage { stage: FunnelKey; label: string; count: number; from: { stage: FunnelKey; count: number } | null }  // a count and its denominator; never show as a rate (base is the rate)
export interface ProgressPeriod { label: string; from: IsoDate; to: IsoDate; stages: FunnelStage[]; effort: { label: string; count: number }[]; enough: boolean; quiet: boolean }
export interface BaseRates { since: IsoDate; requests: number; accepts: number; replies: number; medianDaysToReply: number | null; enough: boolean; minRequests: number }
export interface TodayProgress { planned: number; done: number; requests: number; applications: number; accepted: number; replied: number }
export interface ProgressView { asOf: IsoTime; today: TodayProgress; week: ProgressPeriod; month: ProgressPeriod; base: BaseRates }

// The people plan (#33 seam, #11 Task 10): the day's people, one row each, with the state the API derives.
export type ListGroup = 'level_role' | 'intern_junior' | 'reason_no_role' | 'any_us_role'; // widens DailyEntry.listGroup
export type StepKind = 'request' | 'apply';
export interface NoteFact { text: string; source: SourceLink; inNote: boolean }     // a public-page fact and its link
export interface NoteDraft {
  noteId: Id; text: string; chars: number; maxChars: number;                         // maxChars from config, never hard-coded in the UI
  reasonLine: string; reasonState: 'proposed' | 'confirmed' | 'written';             // the one line that says why this person; Claude only proposes it
  needsYourLine: boolean;                                                            // derived: reasonState === 'proposed' and savedBy === 'claude'
  facts: NoteFact[]; checks: Check[]; savedBy: SavedBy; savedAt: IsoTime; revision: Revision;
}
export interface PlanStep { kind: StepKind; touchId: Id | null; at: IsoTime | null }  // at null: not done yet
// Today as a company queue (#9 company-first ruling, P2): every line is the API's; the page shows them as given.
export interface QueueStanding {
  status: 'new' | 'in_flight' | 'asked_before' | 'replied'; text: string; reason: string; // text: "4 asked 6 days ago, free again Nov 18"
  asked: number; room: number; freeOn: IsoDate | null;                               // the wave: people asked, room left (of 4), the day it is free again
}
/** One fact of a company's profile in the words the page shows: `text` null is "Not known"; `note` is how sure and from where. */
export interface ProfileValue { text: string | null; note: string | null }
export interface ProfileRole {
  postingId: Id; title: string; url: string | null; level: string | null;           // level: "New grad role", "SWE II role"
  age: string; location: string; earlyFit: boolean;                                  // age: "first seen 6 hours ago", "posted 4 days ago"
}
export interface ProfileHistory {
  applied: string | null;                                                            // "You applied on Oct 20; this is a new role."
  passes: string[];                                                                  // "Not now on Nov 7: too big", newest first, up to 3
}
/** What does not change about a company (the Today redesign), every line the API's. */
export interface CompanyProfile {
  builds: ProfileValue; domains: string[];                                           // the judge's sentence and its domains in words
  verdict: ProfileValue; risk: string | null;                                        // the judge's reason for its fit, and its risk line
  stage: ProfileValue; funding: ProfileValue; headcount: ProfileValue;
  hq: ProfileValue; rolePlaces: ProfileValue;                                        // where the open roles at his level are
  everify: ProfileValue; sponsorship: ProfileValue; lca: ProfileValue;               // lca: "6 software LCA filings in FY2024 and FY2025"
  roles: ProfileRole[];                                                              // open roles at his level, early career fits first, up to 5
  people: ProfileValue;                                                              // "2 on record, none asked yet"
  history: ProfileHistory;
}
export interface CompanyQueue {
  sizeLine: string | null; roleLine: string | null; hiring: number; hiringLine: string; sponsorshipLine: string;
  reasons: string[]; standing: QueueStanding; lastTouch: string | null; emailHint: string | null;
  peopleOnRecord: number; peopleLine: string;
  peopleSearchUrl: string; searchSaved: boolean; careersUrl: string | null;          // opened in his browser, never fetched
  terminalLine: string;                                                              // "Knock: Tessera Labs (company 1304), role: Forward Deployed Engineer"
  profile: CompanyProfile;                                                           // what does not change about the company, on every company row
  // Top picks (2026-10-26): why today first, then the three research links. The app never fetches linkedin.com.
  whyToday: string;                                                                  // "New grad role, first seen 6 hours ago"
  opening: QueueOpening | null;
  websiteUrl: string | null;                                                         // https of the company's domain
  linkedinCompanyUrl: string;                                                        // a LinkedIn company search for the name
  // The profile judge (Part of #6 and #15): what the company builds and how well it fits him, read from its own pages.
  judgeLine: string;                                                                 // "Judge: builds X. Fit 72. Risk: Y." or "Judge: not judged yet."
  judgeFit: number | null;                                                           // 0 to 100; null with no fresh judgment
  emailFit: EmailFitView;                                                            // email or LinkedIn only, and why (2026-10-27)
}
/**
 * Whether a cold email is worth it at a company (2026-10-27): `email` or `linkedin_only`, with short reasons, the most
 * important first (every blocker when LinkedIn only), and the website domain it read. It only flags the company.
 */
export interface EmailFitView {
  verdict: 'email' | 'linkedin_only';
  label: string;                                                                     // "Email" or "LinkedIn only"
  reasons: string[];                                                                 // "Website known (acme.com)", "No website on file, so no address pattern"
  website: ProfileValue;                                                             // the domain and how sure it is; text null: none on file
}
/** The opening a pick names: its level and age in words, and whether it is new (opened within 72 hours, visa gate clear). */
export interface QueueOpening {
  postingId: Id; title: string; url: string | null;
  level: string | null;                                                              // "New grad role", "SWE II role"
  age: string;                                                                       // "first seen 6 hours ago", "posted yesterday"
  openedAt: IsoTime;
  fresh: boolean; earlyFit: boolean;                                                 // earlyFit: new grad, early career, SWE I, or open asking 2 years or fewer
  freshTag: string | null;                                                           // "New opening, 6 hours ago"
  appliedNote: string | null;                                                        // "You applied on Oct 20; this is a new role."
}
/** Not now's reasons, in chip order (keys 1 to 8). None of them is a no-go. */
export type PassReason = 'visa' | 'too_big' | 'too_early' | 'role' | 'product' | 'know_it' | 'not_a_fit' | 'other' | 'wrong_company' | 'wrong_location';
export interface PassResult { passedEntryId: Id; company: CompanyRef; added: PlanRow | null; text: string }
/** One company of the bench ("More options"), in the compact shape of a pick row. */
export interface BenchCompany {
  company: CompanyRef & { domain: string | null; hq: string; revision: Revision };
  position: number; lane: ListGroup; role: RoleToName | null; queue: CompanyQueue;
  fresh: boolean; earlyFit: boolean;
}
export interface BenchView {
  asOf: IsoTime; date: IsoDate; companies: BenchCompany[]; room: number; roomText: string;
  emailLane: BenchCompany[];                                                         // the email lane: companies beyond today's list that can be emailed, by rank
  emailLaneText: string;
}
/** One company of the Browse drawer: the bench's shape, `position` the stored rank. `blocked` says why it cannot be swapped in today (null: it can). */
export interface BrowseCompany extends BenchCompany { blocked: string | null; worked: boolean }
export interface BrowseView { asOf: IsoTime; date: IsoDate; companies: BrowseCompany[]; total: number; nextAfter: number | null }
/** What the Browse drawer asks for: a name search, three filters and the cursor (`after`, the stored position of the last row seen; 0 for the first page). */
export interface BrowseParams { q: string; levelRole: boolean; visaOk: boolean; unworked: boolean; after: number; limit?: number }
/** A swap: the chosen company took the pick's slot as `row`; the replaced pick is back on the bench (it is not a Not now). */
export interface SwapResult { replacedEntryId: Id; replaced: CompanyRef; row: PlanRow; text: string }
/**
 * The job list (#156, #193): open engineering postings he reads one by one, newest first by when each was posted
 * (`listAt`). The row's time comes from `listAt`, `postedAt` and `firstSeenAt` (`postedLabel` in lib/format).
 */
export interface JobRow {
  postingId: Id; title: string; url: string; location: string; levelTag: string;
  /** The time the list sorts by; null: Date unknown, listed after every dated row. */
  listAt: IsoTime | null; postedAt: IsoTime | null /* the board's own posting time */; firstSeenAt: IsoTime;
  seenGapS: number | null /* seconds since the board's last good read when Knock first saw it */;
  firstRead: boolean /* found on the board's first read */; repostedFrom: IsoTime | null /* a repost: when Knock first saw the one it repeats */;
  companyId: Id; companyName: string; size: number | null; big: boolean /* known size over 300, or guessed big; size stays null then */;
  saysNoSponsorship: boolean; everify: boolean; yc: boolean; contactedOn: IsoDate | null;
  maybeStaffing: boolean /* work tier 3, staffing-flagged and not promoted (#257) */; forClient: boolean /* opens with client wording (#257) */;
  /** One per company (#309): the company's other postings in this tab under the same filters; 0 when that is off. */
  moreRoles: number;
  /** A job from freehire.me, while its own board cannot be read: when freehire last saw it open. Null: any other source. */
  freehireSeenAt: IsoTime | null;
  h1b: H1bTag | null; /* the company's H-1B tag; null: no H-1B list built (#252) */
  /** Why the row is not in Your level ("Above your level", "Set aside: 10 or fewer people on record"); null in Your level and Other roles. */
  aside: string | null;
}
export interface JobCounts { yourLevel: number; higher: number; other: number; setAside: number }
export interface JobsView { asOf: IsoTime; rows: JobRow[]; total: number; nextAfter: string | null; counts: JobCounts }
/** other: every listed role that is not a software role (#250); set_aside: his level, at a company of 10 or fewer people on record (2026-12-21). */
export type JobsTab = 'your_level' | 'higher' | 'other' | 'set_aside';
/** Check by hand (2026-12-21): a big company Knock cannot read politely right now. */
export interface ByHandCompany {
  companyId: Id; name: string;
  careersUrl: string | null /* the careers page; null while the big employer list has none */;
  careersSystem: string; why: string;
  lastPostingAt: IsoTime | null /* when Knock last first saw a posting of it; null: never */;
}
export interface ByHandView { asOf: IsoTime; companies: ByHandCompany[] }
export type JobsWindow = '1h' | '6h' | '24h' | '7' | '30' | '60' | '90' | 'any';
/** A level chip (#213): the key a row's level tag comes from. Several may be on at once; none means any level. */
export type JobLevel = 'new_grad' | 'early_career' | 'swe1' | 'swe2' | 'entry' | 'not_stated';
export type JobsSize = 'any' | 'small' | 'big' | 'unknown';
/** The H-1B chips (#309): has keeps companies the H-1B list holds with approvals (any trend), none keeps the rest. */
export type JobsH1b = 'any' | 'has' | 'none';
/**
 * What the job list asks for: a tab, a window in days, a size, the contacted filter, a company search and the cursor (`after`, opaque; none for the first page).
 * `h1b` is the H-1B chip, `oneRowPerCompany` shows each company once by its newest posting, `companyId` lists one company's postings (the rows behind "N more roles") (#309).
 */
export interface JobsParams {
  view: JobsTab; window: JobsWindow; size: JobsSize; notContacted: boolean; q: string; levels?: readonly JobLevel[];
  h1b?: JobsH1b; oneRowPerCompany?: boolean; companyId?: Id; after?: string | null; limit?: number;
}
/** Pass: the posting is hidden; the company is untouched. */
export interface PassJobResult { postingId: Id; companyId: Id; passed: boolean }
/**
 * Done (#195): his mark that the posting's company has been reached. `companyId` is the survivor of any merge, `reachedOn`
 * the New York day of the standing mark (the first one when it was already marked), `text` the API's sentence.
 */
export interface DoneResult { postingId: Id; companyId: Id; reachedOn: IsoDate; text: string }
/**
 * Applied (#218): he applied online to the posting. `companyId` is the survivor of any merge, `appliedOn` the New York
 * day (the first one when he had already applied), `text` the API's sentence. The posting leaves the job list for good.
 */
export interface AppliedResult { postingId: Id; companyId: Id; appliedOn: IsoDate; text: string }
/** One posting he applied to: its role and link (may be empty), the company after any merge, the day, and whether it is still open. */
export interface AppliedRow { postingId: Id; companyId: Id; companyName: string; title: string; url: string; appliedOn: IsoDate; open: boolean }
/** `GET /api/applied`: every posting he applied to, newest first. */
export interface AppliedView { asOf: IsoTime; rows: AppliedRow[] }
/** Done taken back: `cleared` is false when there was no mark, and nothing was written. */
export interface ClearDoneResult { companyId: Id; cleared: boolean }
/**
 * Check now (#194): `started`, the request is recorded and the crawl job asked to run; `running`, a check already waits
 * or runs and nothing new was recorded; `not_live`, the request is recorded but nothing was started (not the live
 * checkout, or the job did not start), so it waits for the next crawl.
 */
export interface CheckNowResult { requestedAt: IsoTime; state: 'started' | 'running' | 'not_live' }
/**
 * A site the crawler paused because it pushed back (#327): when, until when (null when it said nothing to wait for),
 * and why in one word.
 */
export interface PausedSite {
  ats: string; at: IsoTime | null; until: IsoTime | null;
  reason: 'too_many' | 'refused' | 'server_error' | 'redirect' | 'network' | 'timeout' | 'unknown' | (string & {});
}
/**
 * How the check is going: `queued` (asked for, a crawl holds the job), `running` with the crawler's counts, `done` with
 * the last check's counts, or `idle` (never ran). `checked` is the boards really read and `skipped` the ones put off
 * because their site paused (audit D). `pausedHosts` are the ATS names the check stopped reading because they said to
 * slow down (`greenhouse`); `paused` gives each with when, until when and why.
 */
export interface CheckStatus {
  state: 'idle' | 'queued' | 'running' | 'done'; checked: number; skipped: number; total: number; new: number;
  startedAt: IsoTime | null; finishedAt: IsoTime | null; pausedHosts: string[]; paused: PausedSite[];
}
/**
 * Interviewing (#349): a mock interview folder in the vault matches a company Knock may still email. `interviewing` asks
 * yes or no for one company; `which` asks which of two or more companies with one name (or none); `details` follows his
 * yes with the round and the next date, both skippable. `folder` is what an answer names; `detail` tells two records apart.
 */
export interface InterviewChoice { companyId: Id; name: string; detail: string }
export interface InterviewQuestion { folder: string; step: 'interviewing' | 'which' | 'details'; text: string; choices: InterviewChoice[] }
export interface InterviewQuestionsView { questions: InterviewQuestion[] }
/** His answer: `closed` names the company his yes closed as Interviewing, empty for a no. */
export interface InterviewAnswered { closed: string[] }
/** The round and next date after a yes (`nextOn` YYYY-MM-DD or null), or his skip. */
export interface InterviewDetails { round: string; nextOn: IsoDate | null; skip: boolean }
/**
 * Sent outside Knock (#354): people he emailed by hand that Knock could still cold-email, in groups (a company, or a
 * domain when Knock has none). `key` is what an answer names; `canAdd` false means no company to add them to, so only
 * Dismiss. `other` holds the groups that are probably not job contacts, folded away but still his to answer.
 */
export interface OwnSentGroup { key: string; name: string; detail: string; addresses: string[]; canAdd: boolean }
export interface OwnSentView { text: string; groups: OwnSentGroup[]; other: OwnSentGroup[] }
/** His answer: the groups added, by name, and how many groups were dismissed. */
export interface OwnSentAnswered { added: string[]; dismissed: number }
/**
 * Set up job alerts (Dec 22): the Workday boards Knock cannot read, by the fitting jobs a month they listed. He sets an
 * email job alert on each careers site with `mailbox`, then ticks it (`setAt`). `reader` is what the alert emails
 * brought so far; `unparsed` counts Workday alerts Knock could not read a job in.
 */
export interface JobAlertBoard { boardId: Id; company: string; careersUrl: string; jobsPerMonth: number; setAt: IsoTime | null; jobsFound: number }
export interface JobAlertReader { lastReadAt: IsoTime | null; lastError: string; emails: number; jobs: number; newPostings: number; unparsed: number; waiting: number }
export interface JobAlertsView { mailbox: string; boards: JobAlertBoard[]; setCount: number; jobsPerMonth: number; reader: JobAlertReader }
export interface JobAlertMarked { boardId: Id; setAt: IsoTime | null }
export interface InFlightCompany { company: CompanyRef; status: 'in_flight' | 'replied'; text: string; reason: string; freeOn: IsoDate | null }
export interface PlanRow {
  entryId: Id; position: number; channel: 'linkedin_request' | 'email'; lane: ListGroup;
  company: CompanyRef & { domain: string | null; hq: string; revision: Revision };
  person: { person: PersonRef; foundOn: SourceLink | null } | null;                  // null: find someone
  role: RoleToName | null; applyUrl: string | null;                                  // null with no role
  reason: string; reasonSources: SourceLink[];                                       // derived: one reason and where it comes from
  note: NoteDraft | null;
  findSomeone: { searchUrl: string; handoff: string } | null;                        // set only when person is null
  emailTouchId: Id | null;                                                           // channel 'email': the Outbox item
  steps: PlanStep[];                                                                 // linkedin_request: request, then apply when there is a role
  state: 'todo' | 'done' | 'skipped';                                                // derived
  carriedFrom: IsoDate | null; revision: Revision;
  queue: CompanyQueue | null;                                                        // set only on a company row (no person, not an email row)
}
/** One sample people log entry. */
export interface LoggedPerson { personId: Id; name: string; title: string; roleKind: RoleKind; added: boolean; noteChars: number; warnings: string[] }
export interface LogPeopleResult { row: PlanRow; people: LoggedPerson[] }
/** One person the next weekday's plan would propose (a dry run, rebuilt at 08:00): findSomeone when nobody is named yet. */
export interface TomorrowRow {
  companyName: string; personName: string | null; roleTitle: string | null;
  channel: 'linkedin_request' | 'email' | null; findSomeone: boolean;
}
export interface PlanView {
  asOf: IsoTime; date: IsoDate; builtAt: IsoTime | null; listJob: JobRunSummary | null;
  notReady: { reason: 'weekend' | 'not_built' | 'job_failed'; text: string } | null;
  rows: PlanRow[]; done: number; total: number;
  linkedinWeek: { used: number; limit: number; hardUsed: number; hardLimit: number };    // the last 7 days: plan quota, and every request against the hard total
  tomorrow: { total: number; text: string; preview: TomorrowRow[] };                     // total is room; preview is a dry run of the next plan
  week: { requests: number; accepts: number; replies: number };
  inFlight: InFlightCompany[];                                                       // waves out in the last 14 days and replies, replies first
  passed: number;                                                                    // picks he said Not now to today (the bench filled each place)
  emailCount: number;                                                                // today's picks whose email fit is `email`
  emailText: string;                                                                 // "5 of today's 8 can be emailed"; empty with no company rows
}

// Done (spec 13.8)
export type InterviewChannel = 'inbound' | 'note_or_referral' | 'application' | 'cold_email';
export type InterviewStage = 'first_call' | 'past_first_call' | 'offer' | 'rejected' | 'closed_by_him' | 'ghosted';
/** His interview record (his outcomes file): how the first call came and where it stands. `outcome` is '' when not known. */
export interface DoneInterview { channel: InterviewChannel; channelLabel: string; stage: InterviewStage; stageLabel: string; outcome: string; firstCallOn: IsoDate | null }
/** `closedAt` is null for a company his interview record counts that he never closed. */
export interface DoneCompany { company: CompanyRef; outcome: 'interview' | 'referral'; outcomeLabel: string; closedAt: IsoTime | null; howStarted: string; imported: boolean; role: string | null; note: string; interview: DoneInterview | null }
/** First calls, one per company he interviewed at: the four channels, then 'not_recorded' only when one has no record. */
export interface ChannelCalls { channel: InterviewChannel | 'not_recorded'; label: string; week: number; allTime: number }
export interface CallsByChannel { weekStart: IsoDate; weekEnd: IsoDate; week: number; allTime: number; channels: ChannelCalls[] }
export interface DoneView {
  asOf: IsoTime; companies: DoneCompany[];
  metrics: { repliesThisMonth: number; repliesPerWeek: { weekOf: IsoDate; count: number }[]; replyRate: { replies: number; firstEmails: number }; referrals: number; interviews: number; calls: CallsByChannel };
}

// Posts (#341): founders' hiring posts from DMtheFounder and the X links he pastes. Their own page, never the job list.
export type PostSource = 'dmtf' | 'x_clip'; // dmtf: read from DMtheFounder; x_clip: a post he pasted
export type PostVerdict = 'fit' | 'other';
export type PostStatus = 'new' | 'dm_sent' | 'emailed' | 'skipped'; // his mark; 'new' until he marks it
/**
 * One post. `url` is the DMtheFounder role page or the X post; `postUrl` the X post when known. `companyId` is a company
 * Knock already knows by the website's domain. `why` says why the verdict; `warning` is a plain line ('' when none), such
 * as a copy of another author's post (`copyOfHandle`) or a pasted post that names none of his roles.
 */
export interface PostRow {
  leadId: Id; source: PostSource; url: string; postUrl: string | null; title: string; text: string;
  authorHandle: string | null; authorName: string | null; authorRole: string | null;
  companyName: string | null; companyWebsite: string | null; companyId: Id | null; location: string | null;
  postedAt: IsoTime | null; firstSeen: IsoTime; verdict: PostVerdict; why: string; warning: string;
  status: PostStatus; statusAt: IsoTime | null; copyOfHandle: string | null;
}
/** A ready search on X, for his own scrolling. */
export interface PostSearch { label: string; url: string }
/** DMtheFounder's last read: when, whether it worked, and its one line (the error when it failed). */
export interface PostPoll { at: IsoTime; ok: boolean; line: string }
/** `GET /api/posts`: the last 30 days, newest first; `other` is capped, `otherCount` is all of them. `poll` is null before the first read. */
export interface PostsView { asOf: IsoTime; fit: PostRow[]; other: PostRow[]; otherCount: number; searches: PostSearch[]; poll: PostPoll | null }
