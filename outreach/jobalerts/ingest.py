"""One alert email into the store: its jobs as postings, through Knock's normal posting path, with the email as evidence.

Each job is matched to its board by the link's tenant and site: the board with that token (the site in any case), else
that tenant's board for the same site on another data center, else, when Knock knows the tenant by another site, a new
board for the company that owns it, added through `sources.boards.add_board` like any board Knock finds. A tenant
Knock does not know waits (`no_board`), and each run tries it again.

A job is one requisition id per tenant and site (`job_alert_job.job_key`): a second alert naming it changes nothing.
On its board, a posting whose native id ends in `_<req>` is the job already (`known`, nothing written). Else the job is
written as a new posting with `crawl.postings.write_postings`, the crawler's own insert, with the alert's New York day
as its posted date (Workday's dates are trusted, so the row sorts by the alert's day however late Knock reads it),
then decided with the crawler's rules and the reader's combiner. Nothing here sends a request: the posting's text
arrives when Workday reads resume and the crawler fetches the bodies it lacks.

One email is one write unit: its `job_alert_mail` row, its jobs' postings, decisions and `job_alert_job` rows commit
together, so a crash re-reads the email whole.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from outreach.crawl.base import JobRef
from outreach.crawl.boardstate import load_board
from outreach.crawl.config import load_crawl_config
from outreach.crawl.decisions import decide_postings
from outreach.crawl.ingest import seen_gap_s
from outreach.crawl.postings import DiffPlan, write_postings
from outreach.identity import follow_merged
from outreach.jobalerts.parse import AlertJob, ParsedAlert, workday_link
from outreach.outcomes.windows import ny_day
from outreach.rules import RulesetNotCurrent
from outreach.sources.boards import BoardRef, add_board
from outreach.store import atomic
from outreach.store.timefmt import ISO_FMT

__all__ = ["MailOutcome", "ingest_mail", "retry_waiting", "decide_waiting", "resolve_board"]


@dataclass(frozen=True)
class MailOutcome:
    result: str  # parsed, unparsed or not_alert; "seen" when the email was read before
    jobs: int  # jobs the email named
    new: int  # postings written
    known: int  # jobs already postings
    waiting: int  # jobs whose board Knock does not know


def _ms_to_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime(ISO_FMT)


def resolve_board(conn: sqlite3.Connection, tenant: str, wd: str, site: str, now: str) -> int | None:
    """The board a job link names (module docstring), adding one for a known tenant's new site; None when Knock does
    not know the tenant."""
    rows = conn.execute(
        "SELECT b.board_id, b.token, b.company_id, b.active FROM board b WHERE b.ats = 'workday' "
        "AND lower(b.token) LIKE ? ESCAPE '\\' ORDER BY b.active DESC, b.board_id",
        (tenant.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + ".wd%",)).fetchall()
    rows = [r for r in rows if r[1].split(".", 1)[0].lower() == tenant.lower()]
    want = f"{tenant}.{wd}/{site}".lower()
    for r in rows:
        if r[1].lower() == want:
            return r[0]
    for r in rows:
        if r[1].split("/", 1)[1].lower() == site.lower():
            return r[0]
    if not rows:
        return None
    owner = follow_merged(conn, rows[0][2])
    ref = BoardRef("workday", f"{tenant}.{wd}/{site}")
    add_board(conn, owner, ref, via="workday job alert", matched_on=f"the alert links tenant {tenant}, whose board "
                                                                     f"{rows[0][1]} Knock has", found_by="careers_page",
              actor="source", now=now)
    row = conn.execute("SELECT board_id FROM board WHERE ats = 'workday' AND token = ?", (ref.token,)).fetchone()
    return row[0] if row else None


def _known(conn: sqlite3.Connection, board_id: int, req_id: str) -> int | None:
    """The posting on the board whose native id ends in `_<req>` (or is the requisition itself), newest first."""
    suffix = "_" + req_id
    for pid, key in conn.execute("SELECT posting_id, source_key FROM posting WHERE board_id = ? "
                                 "ORDER BY posting_id DESC", (board_id,)):
        native = key.rsplit(":", 1)[-1]
        if native.lower().endswith(suffix.lower()) or native.rsplit("/", 1)[-1].lower() == req_id.lower():
            return pid
    return None


def _write(conn: sqlite3.Connection, board_id: int, job: AlertJob, posted_on: str, now: str,
           combiner) -> tuple[int, bool]:
    """The job's posting on the board: (posting_id, True) when this wrote it, (posting_id, False) when it was known."""
    pid = _known(conn, board_id, job.req_id)
    if pid is not None:
        return pid, False
    board = load_board(conn, board_id)
    cfg = load_crawl_config()
    ref = JobRef(native_id=job.path, title=job.title, url=f"https://{board.token.split('/')[0]}.myworkdayjobs.com/"
                 f"{board.token.split('/', 1)[1]}{job.path}", location=job.location, country=None,
                 posted_on=posted_on, body=None)
    ids = write_postings(conn, board, DiffPlan((ref,), (), (), (), ()), now, batch_rows=cfg.batch_rows,
                         seen_gap_s=seen_gap_s(board, now))
    pid = ids[job.path]
    try:
        decide_postings(conn, [pid], batch=cfg.decide_batch, combiner=combiner)
    except RulesetNotCurrent:
        pass  # decided by `decide_waiting` once the crawler has rebuilt
    return pid, True


def ingest_mail(conn: sqlite3.Connection, *, account: str, mail_id: str, received_ms: int, parsed: ParsedAlert,
                now: str, combiner=None) -> MailOutcome:
    """Store one email (module docstring). An email already read changes nothing."""
    if conn.execute("SELECT 1 FROM job_alert_mail WHERE mail_id = ?", (mail_id,)).fetchone():
        return MailOutcome("seen", 0, 0, 0, 0)
    received = _ms_to_iso(received_ms)
    posted_on = ny_day(received)
    new = known = waiting = 0
    with atomic(conn, "job_alert_mail"):
        conn.execute("INSERT INTO job_alert_mail(mail_id, account, received_at, sender, subject, result, jobs, read_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (mail_id, account, received, parsed.sender[:300], parsed.subject[:300], parsed.result,
                      len(parsed.jobs), now))
        for job in parsed.jobs:
            if conn.execute("SELECT 1 FROM job_alert_job WHERE job_key = ?", (job.key,)).fetchone():
                continue
            board_id = resolve_board(conn, job.tenant, job.wd, job.site, now)
            if board_id is None:
                outcome, pid = "no_board", None
                waiting += 1
            else:
                pid, wrote = _write(conn, board_id, job, posted_on, now, combiner)
                outcome = "new" if wrote else "known"
                new += wrote
                known += not wrote
            conn.execute(
                "INSERT INTO job_alert_job(job_key, tenant, token, req_id, title, location, url, mail_id, board_id, "
                "posting_id, outcome, seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job.key, job.tenant, job.token, job.req_id, job.title, job.location, job.url, mail_id, board_id, pid,
                 outcome, now))
    return MailOutcome(parsed.result, len(parsed.jobs), new, known, waiting)


def retry_waiting(conn: sqlite3.Connection, now: str, combiner=None) -> int:
    """Try each job whose board Knock did not know again; returns how many found their board."""
    found = 0
    rows = conn.execute("SELECT j.job_key, j.url, j.title, j.location, m.received_at FROM job_alert_job j "
                        "JOIN job_alert_mail m ON m.mail_id = j.mail_id WHERE j.outcome = 'no_board' "
                        "ORDER BY j.seen_at, j.job_key").fetchall()
    for key, url, title, location, received in rows:
        got = workday_link(url)
        if got is None:
            continue
        tenant, wd, site, path, req, _, _ = got
        with atomic(conn, "job_alert_retry"):
            board_id = resolve_board(conn, tenant, wd, site, now)
            if board_id is None:
                continue
            job = AlertJob(tenant=tenant, wd=wd, site=site, path=path, req_id=req, title=title, location=location)
            pid, wrote = _write(conn, board_id, job, ny_day(received), now, combiner)
            conn.execute("UPDATE job_alert_job SET board_id = ?, posting_id = ?, outcome = ? WHERE job_key = ?",
                         (board_id, pid, "new" if wrote else "known", key))
            found += 1
    return found


def decide_waiting(conn: sqlite3.Connection, combiner=None) -> int:
    """Decide every posting the alerts wrote that has no current decision (a ruleset change left it). Returns how
    many it decided; none while the store's ruleset is not this code's (the crawler rebuilds first)."""
    ids = [r[0] for r in conn.execute(
        "SELECT j.posting_id FROM job_alert_job j JOIN posting p ON p.posting_id = j.posting_id "
        "LEFT JOIN decision d ON d.posting_id = p.posting_id "
        "AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
        "WHERE j.outcome = 'new' AND p.closed_at IS NULL AND d.posting_id IS NULL ORDER BY j.posting_id")]
    if not ids:
        return 0
    try:
        return len(decide_postings(conn, ids, batch=load_crawl_config().decide_batch, combiner=combiner))
    except RulesetNotCurrent:
        return 0
