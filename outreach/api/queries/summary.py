"""Knock's own summary (`GET /api/summary`): one read of the numbers other tools ask Knock for, each from the view
that shows it, so the summary never disagrees with a page. Nothing here writes, and nothing new is defined here
except which job runs count as real failures (below).

- `replies_waiting`: the Replies waiting list (`replies.replies_waiting`, `own_mail.WAITING_SQL`).
- `needs_you`: the items that truly need him (`needs_you.open_rows`, the sidebar badge's rows): notes and data gaps
  are not in it.
- `outbox`: the Outbox's own groups (`outbox.outbox_view`): `drafted` is its To review group, `approved` its Approved
  group (approved, not yet sent), and the oldest of those by `message.approved_at`.
- `this_week`: the New York week (`windows.week_bounds`, Monday to Sunday) the Done page counts replies in: first
  emails sent (`touch.first_sent_at`, as the Done page's reply rate counts them), replies (`done.reply_times`) and
  bounces (`touch.bounced_at`).
- `interviewing`: the companies he interviewed at, the Done page's Interviews count (`interviews.records`: closed as
  interview, or with an interview record; each surviving company once), and the Interviewing questions the Jobs page
  still asks (`interviews.questions.list_questions`).
- `jobs`: each job's newest run (`jobs.last_runs`), its real failures in the last 14 days and its stuck runs (still
  `running` past `run_bound_s`, the bound past which its next start closes them).

A real failure is a `failed` run. Two kinds of run were written `failed` before they became `partial` and are not
counted: a sender tick another writer locked out (the next tick retries) and a reader night stopped by the Claude
limit (a call that never reached the model: zero API time, zero cost, zero tokens).
"""
import sqlite3
from datetime import datetime, timedelta, timezone

from outreach.api.models.summary import (
    HeldCount, InterviewingCompany, InterviewingSummary, JobsSummary, JobSummary, KnockSummary, NeedsYouCount,
    OutboxSummary, RepliesWaiting, ReplyWaiting, ThisWeek,
)
from outreach.api.queries import done, jobs, needs_you, outbox, replies
from outreach.api.queries.holds import hold_zone
from outreach.interviews import calls, changes
from outreach.api.queries.outcomes import by_ids
from outreach.interviews.folders import interview_root
from outreach.interviews.questions import list_questions
from outreach.interviews.records import interview_companies
from outreach.outcomes.windows import NY, day_bounds_utc, week_bounds
from outreach.sending.config import SendConfig
from outreach.store.timefmt import ISO_FMT
from outreach.store.writes import run_bound_s

FAILED_DAYS = 14
# `failed` runs written before these became `partial` (see the module text); their error text says which.
_NOT_REAL_FAILURE = (
    "(job = 'sender' AND error LIKE 'the store is locked by another writer%') OR "
    "(job = 'read_postings' AND error LIKE '%\"duration\\_api\\_ms\":0,%' ESCAPE '\\' "
    "AND error LIKE '%\"total\\_cost\\_usd\":0,%' ESCAPE '\\' AND error LIKE '%\"output\\_tokens\":0,%' ESCAPE '\\')")


def _moment(text: str) -> datetime:
    return datetime.strptime(text, ISO_FMT).replace(tzinfo=timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.strftime(ISO_FMT)


def _replies_waiting(conn: sqlite3.Connection) -> RepliesWaiting:
    rows = replies.replies_waiting(conn)
    return RepliesWaiting(count=len(rows), items=[ReplyWaiting(company=r.company, replied_at=r.replied_at)
                                                  for r in rows])


def _needs_you(conn: sqlite3.Connection, now: str) -> NeedsYouCount:
    rows = needs_you.open_rows(conn, now)
    return NeedsYouCount(count=len(rows), oldest_created_at=min((r["created_at"] for r in rows), default=None))


def _outbox(conn: sqlite3.Connection, now: str, cfg: SendConfig, old_sender_loaded: bool) -> OutboxSummary:
    view = outbox.outbox_view(conn, now, cfg, old_sender_loaded=old_sender_loaded)
    approved = {i.message_id for i in view.items if i.group == "approved"}
    stamps = [r[0] for r in by_ids(conn, "SELECT approved_at FROM message WHERE message_id IN ({ids})", approved)
              if r[0] is not None]
    age = (_moment(now) - _moment(min(stamps))).days if stamps else None
    zone = hold_zone(conn)
    return OutboxSummary(drafted=view.counts.review, approved=view.counts.approved,
                         oldest_approved_age_days=max(age, 0) if age is not None else None,
                         held=HeldCount(emails=zone.back_emails, companies=len(zone.back)),
                         parked=HeldCount(emails=zone.parked_emails, companies=len(zone.parked)))


def _this_week(conn: sqlite3.Connection, now: str) -> ThisWeek:
    monday, sunday = week_bounds(now)
    start, end = day_bounds_utc(monday)[0], day_bounds_utc(sunday)[1]
    first = conn.execute("SELECT count(*) FROM touch WHERE first_sent_at >= ? AND first_sent_at < ?",
                         (start, end)).fetchone()[0]
    bounces = conn.execute("SELECT count(*) FROM touch WHERE bounced_at >= ? AND bounced_at < ?",
                           (start, end)).fetchone()[0]
    return ThisWeek(timezone=NY.key, week_start=monday, week_end=sunday, from_utc=start, to_utc=end,
                    first_emails_sent=first, replies=len(done.reply_times(conn, start, end)), bounces=bounces)


def _interviewing(conn: sqlite3.Connection, now: str) -> InterviewingSummary:
    """`closed_at` is the close for a closed company; for one his interview record counts and he never closed, it is
    when that record was written (always a string: the schema 1 contract other tools read). `next_on` is the saved
    answer's next date, else the company's next call from today on (a kept call, or his record's first call date)."""
    latest = {r[0]: (r[1], r[2]) for r in conn.execute("""
        SELECT a.company_id, nullif(a.round, ''), a.next_on FROM interview_answer a
        WHERE a.answer = 'yes' AND a.folder = (SELECT folder FROM interview_answer b WHERE b.company_id = a.company_id
                                                AND b.answer = 'yes' ORDER BY answered_at DESC, folder LIMIT 1)
    """)}
    rows = [(r.name, r.status_at if r.close_reason else r.record.recorded_at, r.company_id)
            for r in interview_companies(conn)]
    rows.sort(key=lambda r: (r[1], r[2]), reverse=True)
    ahead = calls.next_dates(conn, now)
    companies = [InterviewingCompany(company=name, closed_at=at, round=latest.get(cid, (None, None))[0],
                                     next_on=latest.get(cid, (None, None))[1] or ahead.get(cid, (None, None))[0])
                 for name, at, cid in rows]
    return InterviewingSummary(count=len(companies), open_questions=len(list_questions(conn, interview_root())),
                               companies=companies, new_calls=len(calls.pending(conn)),
                               call_changes=len(changes.pending(conn)))


def _jobs(conn: sqlite3.Connection, now: str) -> JobsSummary:
    since = _stamp(_moment(now) - timedelta(days=FAILED_DAYS))
    failed = dict(conn.execute(
        f"SELECT job, count(*) FROM job_run WHERE status = 'failed' AND started_at >= ? AND NOT ({_NOT_REAL_FAILURE}) "
        "GROUP BY job", (since,)).fetchall())
    stuck: dict[str, int] = {}
    for job, started_at in conn.execute("SELECT job, started_at FROM job_run WHERE status = 'running'"):
        if _moment(started_at) <= _moment(now) - timedelta(seconds=run_bound_s(job)):
            stuck[job] = stuck.get(job, 0) + 1
    runs = [JobSummary(job=r.job, status=r.status, started_at=r.started_at, finished_at=r.finished_at, error=r.error,
                       late=r.late, failed_14d=failed.get(r.job, 0), stuck=stuck.get(r.job, 0))
            for r in jobs.last_runs(conn, now)]
    return JobsSummary(failed_14d=sum(failed.values()), stuck=sum(stuck.values()), runs=runs)


def knock_summary(conn: sqlite3.Connection, now: str, cfg: SendConfig, *, old_sender_loaded: bool) -> KnockSummary:
    """Knock's own numbers at `now` (canonical UTC), read inside the caller's snapshot."""
    return KnockSummary(as_of=now, replies_waiting=_replies_waiting(conn), needs_you=_needs_you(conn, now),
                        outbox=_outbox(conn, now, cfg, old_sender_loaded), this_week=_this_week(conn, now),
                        interviewing=_interviewing(conn, now), jobs=_jobs(conn, now))
