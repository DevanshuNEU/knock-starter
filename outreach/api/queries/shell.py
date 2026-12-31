"""The shell summary: the sidebar's counts and the sender line, in one read.

A dozen counts and no per-row query: every number reads the same rows the view it summarizes reads, through that
view's own count (`done_count`, `applied_count`, `no_go_count`, `open_count`), so the sidebar never disagrees with the
page it links to. The sender line is health's (`sender_summary`), which reads the sender's state and today's numbers
without the queue's schedule. The ones with no view of their own are counted here:

- `draftsToReview`: the Outbox's `review` group: an open email thread whose current message (the newest that is not
  planned or skipped) is a draft, at a company that is neither closed, removed nor paused;
- `unhandledReplies`: replies waiting (`replies.waiting_count`, #351): replied, still `unsorted`, and not answered by
  him since the person last wrote. The Outbox's replied group reads the same rule.
"""
import sqlite3

from outreach.api.models.pipeline import PipelineLine
from outreach.api.models.shell import ShellSummary
from outreach.api.queries import applied, done, jobs, needs_you, no_go, replies
from outreach.api.queries.company import merge_parents, survivor_of
from outreach.api.queries.outcomes import by_ids
from outreach.api.queries.sending import sender_summary
from outreach.pipeline import alarms

_DRAFTS = (
    "SELECT p.company_id, p.person_id FROM touch t JOIN person p ON p.person_id = t.person_id JOIN ("
    "SELECT touch_id, state, ROW_NUMBER() OVER (PARTITION BY touch_id ORDER BY seq DESC) AS n FROM message "
    "WHERE state NOT IN ('planned', 'skipped')) m ON m.touch_id = t.touch_id AND m.n = 1 "
    "WHERE t.state = 'open' AND m.state = 'drafted'")


def drafts_to_review(conn: sqlite3.Connection) -> int:
    """Drafts the Outbox lists under Drafts to review: not at a closed, removed or paused company, and not to a
    person or company on the no-go list (those are Closed there, #149)."""
    drafts = [(r[0], r[1]) for r in conn.execute(_DRAFTS)]
    if not drafts:
        return 0
    parents = merge_parents(conn)
    owners = {survivor_of(parents, c) for c, _ in drafts}
    open_company = {r["company_id"] for r in by_ids(
        conn, "SELECT company_id FROM company WHERE status NOT IN ('closed', 'removed') AND paused_at IS NULL "
              "AND company_id IN ({ids})", owners)}
    no_go_people, no_go_companies = set(), set()
    for r in conn.execute("SELECT person_id, company_id FROM no_go WHERE lifted_at IS NULL"):
        if r["person_id"] is not None:
            no_go_people.add(r["person_id"])
        else:
            no_go_companies.add(survivor_of(parents, r["company_id"]))
    return sum(1 for c, p in drafts
               if survivor_of(parents, c) in open_company and survivor_of(parents, c) not in no_go_companies
               and p not in no_go_people)


def pipeline_line(conn: sqlite3.Connection, now: str) -> PipelineLine:
    """The sidebar's scorecard line: the newest stored card in words, and the alarms that hold now. Reads only. A store
    that cannot answer, a config file that does not load or a card that does not parse gives a bad line, "Scorecard
    unavailable", with the error's kind in `alarms`: an error is not an empty line, and it does not fail the whole
    summary either."""
    try:
        found = alarms.check(conn, now)
        return PipelineLine(text=alarms.scorecard_line(conn), alarms=[a.text for a in found],
                            tone="bad" if found else "idle")
    except (sqlite3.Error, ValueError, KeyError, OSError) as e:
        return PipelineLine(text="Scorecard unavailable", alarms=[type(e).__name__], tone="bad")


def shell_summary(conn: sqlite3.Connection, now: str, *, old_sender_loaded: bool) -> ShellSummary:
    return ShellSummary(
        as_of=now, unhandled_replies=replies.waiting_count(conn),
        drafts_to_review=drafts_to_review(conn),
        open_review_items=needs_you.open_count(conn, now), no_go_count=no_go.no_go_count(conn),
        done_count=done.done_count(conn), applied_count=applied.applied_count(conn),
        sending=sender_summary(conn, now, old_sender_loaded=old_sender_loaded),
        replies_this_month=done.replies_this_month(conn, now), jobs=jobs.last_runs(conn, now),
        pipeline=pipeline_line(conn, now))
