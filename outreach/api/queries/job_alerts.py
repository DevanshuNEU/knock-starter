"""Set up job alerts (Dec 22): the ranked Workday boards with his ticks, and the tick itself.

The boards are `outreach.jobalerts.rank.ranked_boards`; the mailbox is the sender account the alert reader reads
(`outreach.jobalerts.__main__.mailbox_account`'s rule: the first of kind mailapp). Reading writes nothing. A tick is one
`job_alert_setup` row per board, kept when he takes it back (`set_at` null)."""
import sqlite3

from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.models.job_alerts import JobAlertBoard, JobAlertMarkBody, JobAlertMarked, JobAlertReader, \
    JobAlertsView
from outreach.jobalerts.config import load_alert_config
from outreach.jobalerts.parse import is_receipt
from outreach.jobalerts.rank import ranked_boards
from outreach.sending.config import load_config


def _mailbox() -> str:
    return next((a.address for a in load_config().accounts if a.kind == "mailapp" and a.mailapp_account), "")


def _reader(conn: sqlite3.Connection, mailbox: str) -> JobAlertReader:
    state = conn.execute("SELECT last_ok_at, last_error FROM job_alert_reader WHERE account = ?",
                         (mailbox,)).fetchone()
    mails = dict(conn.execute("SELECT result, count(*) FROM job_alert_mail WHERE result = 'parsed' GROUP BY result"))
    # An unreadable alert stored before receipts were told apart (Dec 22) is not counted when its subject is a receipt.
    mails["unparsed"] = sum(1 for (subject,) in conn.execute(
        "SELECT subject FROM job_alert_mail WHERE result = 'unparsed'") if not is_receipt(subject))
    jobs = dict(conn.execute("SELECT outcome, count(*) FROM job_alert_job GROUP BY outcome").fetchall())
    return JobAlertReader(
        last_read_at=state[0] if state else None, last_error=state[1] if state else "",
        emails=mails.get("parsed", 0) + mails.get("unparsed", 0), jobs=sum(jobs.values()),
        new_postings=jobs.get("new", 0), unparsed=mails.get("unparsed", 0), waiting=jobs.get("no_board", 0))


def view(conn: sqlite3.Connection) -> JobAlertsView:
    cfg = load_alert_config()
    ranked = ranked_boards(conn, top=cfg.top, window_days=cfg.window_days)
    ticks = dict(conn.execute("SELECT board_id, set_at FROM job_alert_setup").fetchall())
    found = dict(conn.execute("SELECT board_id, count(*) FROM job_alert_job WHERE board_id IS NOT NULL "
                              "GROUP BY board_id").fetchall())
    boards = [JobAlertBoard(board_id=b.board_id, company=b.company, careers_url=b.careers_url,
                            jobs_per_month=max(1, round(b.per_month)), set_at=ticks.get(b.board_id),
                            jobs_found=found.get(b.board_id, 0)) for b in ranked]
    mailbox = _mailbox()
    return JobAlertsView(mailbox=mailbox, boards=boards, set_count=sum(1 for b in boards if b.set_at),
                         jobs_per_month=sum(b.jobs_per_month for b in boards), reader=_reader(conn, mailbox))


def mark(ctx: WriteCtx, board_id: int, body: JobAlertMarkBody) -> JobAlertMarked:
    row = ctx.conn.execute("SELECT ats FROM board WHERE board_id = ?", (board_id,)).fetchone()
    if row is None or row[0] != "workday":
        raise ApiProblem("not_found", f"Board {board_id} is not a Workday board Knock knows.")
    set_at = ctx.now if body.set else None
    ctx.conn.execute(
        "INSERT INTO job_alert_setup(board_id, set_at, updated_at) VALUES (?, ?, ?) ON CONFLICT(board_id) DO UPDATE "
        "SET set_at = CASE WHEN excluded.set_at IS NULL THEN NULL ELSE coalesce(job_alert_setup.set_at, "
        "excluded.set_at) END, updated_at = excluded.updated_at", (board_id, set_at, ctx.now))
    kept = ctx.conn.execute("SELECT set_at FROM job_alert_setup WHERE board_id = ?", (board_id,)).fetchone()[0]
    return JobAlertMarked(board_id=board_id, set_at=kept)
