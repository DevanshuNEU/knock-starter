"""The shell summary: `ShellSummary` as in `web/src/api/types.ts`."""
from outreach.api.models.base import Wire
from outreach.api.models.health import JobRunSummary, SenderSummary
from outreach.api.models.pipeline import PipelineLine


class ShellSummary(Wire):
    as_of: str
    unhandled_replies: int  # email threads whose reply he has not sorted
    drafts_to_review: int  # the Outbox's review rows
    open_review_items: int
    no_go_count: int
    done_count: int
    applied_count: int  # postings he applied to (#218), the Applied list's rows
    sending: SenderSummary
    replies_this_month: int
    jobs: list[JobRunSummary]
    pipeline: PipelineLine | None  # the scorecard line; "Scorecard unavailable" (bad) when it could not be built
