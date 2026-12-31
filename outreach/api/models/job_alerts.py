"""Set up job alerts (Dec 22): the Workday boards Knock cannot read, for him to set an email job alert on each, and
what the alert reader has read so far."""
from pydantic import Field, StrictBool

from outreach.api.models.base import Wire, WireRequest


class JobAlertBoard(Wire):
    board_id: int
    company: str
    careers_url: str        # the board's careers site, opened in his own browser
    jobs_per_month: int     # fitting jobs a month it listed before Knock lost it, at least 1
    set_at: str | None      # when he ticked "alert set"; null until then
    jobs_found: int         # jobs its alerts brought in so far


class JobAlertReader(Wire):
    last_read_at: str | None  # the last run that read the mailbox whole
    last_error: str           # why the last run could not read it; empty when it could
    emails: int               # alert emails read
    jobs: int                 # jobs they named
    new_postings: int         # of those, postings the alerts added to Jobs
    unparsed: int             # Workday alerts Knock could not read a job in (shown, never dropped)
    waiting: int              # jobs on a Workday site Knock does not know yet


class JobAlertsView(Wire):
    mailbox: str                 # the address to sign up with; empty when Knock has no mailbox it can read
    boards: list[JobAlertBoard]  # by jobs a month, most first
    set_count: int
    jobs_per_month: int          # all the listed boards together
    reader: JobAlertReader


class JobAlertMarkBody(WireRequest):
    set: StrictBool = Field(description="true: he set the board's alert; false: take the tick back")


class JobAlertMarked(Wire):
    board_id: int
    set_at: str | None
