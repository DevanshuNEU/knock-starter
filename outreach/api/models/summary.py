"""`GET /api/summary`: Knock's own numbers in one read, for tools outside the web app (another dashboard).

The field names are snake_case on the wire, unlike every other view: this shape is a contract other tools read, and
`docs/api-summary.md` documents it field by field. `schema` is its version; a change to the shape bumps it.
"""
from pydantic import ConfigDict, Field

from outreach.api.models.base import Wire

SUMMARY_SCHEMA = 1


class Snake(Wire):
    """Wire with the field names as they are (snake_case), not camelCase."""

    model_config = ConfigDict(alias_generator=None)


class ReplyWaiting(Snake):
    company: str
    replied_at: str


class RepliesWaiting(Snake):
    count: int
    items: list[ReplyWaiting]


class NeedsYouCount(Snake):
    count: int
    oldest_created_at: str | None


class HeldCount(Snake):
    emails: int
    companies: int


class OutboxSummary(Snake):
    drafted: int
    approved: int
    oldest_approved_age_days: int | None
    # Added 2026-12-21 under schema 1 (the hold zone): approved emails a reply holds, split by whether anything new
    # came from the company since he handled the reply. `held` waits on him; `parked` does not.
    held: HeldCount
    parked: HeldCount


class ThisWeek(Snake):
    timezone: str
    week_start: str  # the Monday, a New York date
    week_end: str  # the Sunday, included
    from_utc: str  # the Monday's New York midnight, included
    to_utc: str  # the next Monday's New York midnight, not included
    first_emails_sent: int
    replies: int
    bounces: int


class InterviewingCompany(Snake):
    company: str
    closed_at: str
    round: str | None
    next_on: str | None


class InterviewingSummary(Snake):
    count: int
    companies: list[InterviewingCompany]
    open_questions: int
    new_calls: int  # added 2026-12-21 under schema 1: calls read from his mail waiting for his Keep or Not a call
    call_changes: int  # added 2026-12-22 under schema 1: cancels and moves read from his mail waiting for his click


class JobSummary(Snake):
    job: str
    status: str
    started_at: str
    finished_at: str | None
    error: str
    late: bool
    failed_14d: int
    stuck: int


class JobsSummary(Snake):
    failed_14d: int
    stuck: int
    runs: list[JobSummary]


class KnockSummary(Snake):
    schema_version: int = Field(SUMMARY_SCHEMA, alias="schema")
    as_of: str
    replies_waiting: RepliesWaiting
    needs_you: NeedsYouCount
    outbox: OutboxSummary
    this_week: ThisWeek
    interviewing: InterviewingSummary
    jobs: JobsSummary
